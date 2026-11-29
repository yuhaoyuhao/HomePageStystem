"""电子收据与 Excel 导出。

这两块此前是测试空白：收据模块含全系统唯一的**免登录端点**，测试里 0 处提及；
两个导出接口一个只断言了 status_code，另一个从未被调用过。
"""
import io
from datetime import timedelta

from conftest import CUR_MONTH_STR, TODAY, bills_of, deposit_bill_of, travel_to
from openpyxl import load_workbook


def _sign_and_bill(client, admin, base_data, **over):
    """签一份合同并出一张当月账单，返回 (合同, 账单)。"""
    payload = {
        "room_id": base_data["room1"],
        "tenant_id": base_data["tenant_id"],
        "start_date": TODAY.replace(day=1).isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1200",
        "deposit": "0",
        "payment_day": 1,
    }
    payload.update(over)
    r = client.post("/api/v1/leases", headers=admin, json=payload)
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    client.post("/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    return lease, bill


# ---------------- 电子收据 ----------------
class TestReceipt:
    def test_issued_receipt_is_an_immutable_snapshot(self, client, admin, base_data):
        from app.core.database import SessionLocal
        from app.domain.charges import Charges
        from app.models.models import Bill, Tenant

        _, bill = _sign_and_bill(client, admin, base_data)
        first_payment = client.post(
            f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "300", "pay_method": "cash"}
        ).json()["data"]["payment"]
        codes = [
            client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json=body).json()["data"]["code"]
            for body in ({}, {"payment_id": first_payment["id"]})
        ]
        before = [client.get(f"/api/v1/public/receipts/{code}").json()["data"] for code in codes]
        assert all(item["snapshot_status"] == "issued" for item in before)

        client.put("/api/v1/config", headers=admin, json={"items": {"company_name": "后来改名的公司"}})
        response = client.post(
            f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "400", "pay_method": "wechat"}
        )
        assert response.status_code == 200, response.text
        with SessionLocal() as db:
            updated_bill = db.get(Bill, bill["id"])
            Charges.of(updated_bill).adjust_total_to("1300").apply_to(updated_bill)
            db.get(Tenant, base_data["tenant_id"]).name = "改名后的租客"
            db.commit()
        with travel_to(TODAY + timedelta(days=1)):
            after = [client.get(f"/api/v1/public/receipts/{code}").json()["data"] for code in codes]
        assert after == before

    def test_public_page_needs_no_login(self, client, admin, base_data):
        _, bill = _sign_and_bill(client, admin, base_data)
        client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "1200", "pay_method": "wechat"})

        code = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
        assert len(code) == 16, "短码要够长才不可枚举"

        # 关键：这是全系统唯一不需要令牌的端点
        r = client.get(f"/api/v1/public/receipts/{code}")
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert data["bill"]["bill_no"] == bill["bill_no"]
        assert data["bill"]["amount_received"] == 1200.0
        assert data["bill"]["remaining"] == 0.0
        assert len(data["payments"]) == 1 and data["payments"][0]["method"] == "微信"

    def test_signer_is_the_issuing_user_and_frozen(self, client, admin, base_data):
        """收款人签字默认是签发收据的登录人姓名；之后改了账号姓名，已签发的收据不变。"""
        from app.core.database import SessionLocal
        from app.models.models import SysUser

        _, bill = _sign_and_bill(client, admin, base_data)
        client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "1200", "pay_method": "wechat"})
        name = client.get("/api/v1/auth/me", headers=admin).json()["data"]["real_name"]
        assert name
        code = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
        assert client.get(f"/api/v1/public/receipts/{code}").json()["data"]["signer_name"] == name

        with SessionLocal() as db:
            db.query(SysUser).filter(SysUser.username == "admin").one().real_name = "改名后的管理员"
            db.commit()
        assert client.get(f"/api/v1/public/receipts/{code}").json()["data"]["signer_name"] == name

    def test_public_page_is_masked(self, client, admin, base_data):
        """收据是发给租客看的，不能带电话与证件号。"""
        _, bill = _sign_and_bill(client, admin, base_data)
        client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "100", "pay_method": "cash"})
        code = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]

        body = client.get(f"/api/v1/public/receipts/{code}").text
        assert "13800000001" not in body, "不能出现租客电话"
        assert "110101199001011234" not in body and "id_card" not in body, "不能出现证件号"
        assert "张三" in body, "租客姓名要有，否则收据没法认人"

    def test_code_is_idempotent_per_target(self, client, admin, base_data):
        """同一账单重复请求返回同一码；指定收款则是另一张收据。"""
        _, bill = _sign_and_bill(client, admin, base_data)
        pay = client.post(
            f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "500", "pay_method": "cash"}
        ).json()["data"]["payment"]

        first = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
        again = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
        assert first == again, "整单收据应复用同一短码"

        per_payment = client.post(
            f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={"payment_id": pay["id"]}
        ).json()["data"]["code"]
        assert per_payment != first, "按笔收款的收据是独立的一张"

        data = client.get(f"/api/v1/public/receipts/{per_payment}").json()["data"]
        assert data["is_payment_receipt"] is True and len(data["payments"]) == 1

    def test_concurrent_whole_bill_receipts_reuse_one_active_code(self, client, admin, base_data):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        _, bill = _sign_and_bill(client, admin, base_data)
        start = Barrier(2)

        def issue():
            start.wait(timeout=5)
            response = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={})
            assert response.status_code == 200, response.text
            return response.json()["data"]["code"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = [pool.submit(issue) for _ in range(2)]
            assert first.result(timeout=10) == second.result(timeout=10)

    def test_admin_can_revoke_and_reissue_receipt(self, client, admin, base_data):
        """撤销只让旧码失效，重签生成新码并保留替代关系。"""
        from app.core.database import SessionLocal
        from app.models.models import Receipt

        _, bill = _sign_and_bill(client, admin, base_data)
        code = client.post(
            f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}
        ).json()["data"]["code"]
        revoke = client.post(
            f"/api/v1/receipts/{code}/revoke", headers=admin,
            json={"reason": "链接误发"},
        )
        assert revoke.status_code == 200, revoke.text
        assert client.get(f"/api/v1/public/receipts/{code}").status_code == 404

        reissue = client.post(
            f"/api/v1/receipts/{code}/reissue", headers=admin,
            json={"reason": "重新签发"},
        )
        assert reissue.status_code == 200, reissue.text
        new_code = reissue.json()["data"]["code"]
        assert new_code != code
        assert client.get(f"/api/v1/public/receipts/{new_code}").status_code == 200
        with SessionLocal() as db:
            old = db.query(Receipt).filter(Receipt.code == code).one()
            fresh = db.query(Receipt).filter(Receipt.code == new_code).one()
            assert old.revoked_at is not None
            assert old.replacement_id == fresh.id
            assert fresh.revoked_at is None
        repeated = client.post(
            f"/api/v1/receipts/{code}/reissue", headers=admin,
            json={"reason": "网络重试"},
        )
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["data"]["code"] == new_code

    def test_receipt_revoke_requires_admin_and_is_idempotent(self, client, admin, base_data):
        _, bill = _sign_and_bill(client, admin, base_data)
        code = client.post(
            f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}
        ).json()["data"]["code"]
        client.post(
            "/api/v1/users", headers=admin,
            json={"username": "receipt_staff", "real_name": "房管员", "password": "Staff#Test2026", "role": "staff"},
        )
        token = client.post(
            "/api/v1/auth/login", json={"username": "receipt_staff", "password": "Staff#Test2026"}
        ).json()["data"]["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        assert client.post(f"/api/v1/receipts/{code}/revoke", headers=headers, json={}).status_code == 403
        first = client.post(f"/api/v1/receipts/{code}/revoke", headers=admin, json={})
        second = client.post(f"/api/v1/receipts/{code}/revoke", headers=admin, json={})
        assert first.status_code == second.status_code == 200
        assert client.get(f"/api/v1/public/receipts/{code}").status_code == 404

    def test_payment_receipt_only_shows_that_payment(self, client, admin, base_data):
        _, bill = _sign_and_bill(client, admin, base_data)
        first = client.post(
            f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "300", "pay_method": "cash"}
        ).json()["data"]["payment"]
        client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "400", "pay_method": "wechat"})

        whole = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
        single = client.post(
            f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={"payment_id": first["id"]}
        ).json()["data"]["code"]

        assert len(client.get(f"/api/v1/public/receipts/{whole}").json()["data"]["payments"]) == 2
        only = client.get(f"/api/v1/public/receipts/{single}").json()["data"]["payments"]
        assert len(only) == 1 and only[0]["amount"] == 300.0

    def test_unknown_or_voided_code_is_404(self, client, admin, base_data):
        assert client.get("/api/v1/public/receipts/deadbeefdeadbeef").status_code == 404

        # 未收款的账单可以先生成收据，随后作废 → 链接必须立刻失效
        _, bill = _sign_and_bill(client, admin, base_data)
        code = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
        assert client.get(f"/api/v1/public/receipts/{code}").status_code == 200
        assert client.post(f"/api/v1/bills/{bill['id']}/void", headers=admin).status_code == 200
        assert client.get(f"/api/v1/public/receipts/{code}").status_code == 404, "作废后分享链接应失效"

    def test_cannot_create_receipt_for_voided_bill(self, client, admin, base_data):
        _, bill = _sign_and_bill(client, admin, base_data)
        client.post(f"/api/v1/bills/{bill['id']}/void", headers=admin)
        assert client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).status_code == 400

    def test_payment_must_belong_to_the_bill(self, client, admin, base_data):
        """拿别的账单的收款 id 来开收据，应当 404 而不是开出一张错的。"""
        _, bill = _sign_and_bill(client, admin, base_data)
        tenant2 = client.post(
            "/api/v1/tenants", headers=admin, json={"name": "王二", "phone": "13800000009"}
        ).json()["data"]["id"]
        other = client.post(
            "/api/v1/leases",
            headers=admin,
            json={
                "room_id": base_data["room2"],
                "tenant_id": tenant2,
                "start_date": TODAY.replace(day=1).isoformat(),
                "end_date": (TODAY + timedelta(days=200)).isoformat(),
                "rent_price": "900",
                "deposit": "500",
            },
        ).json()["data"]
        other_bill = deposit_bill_of(client, admin, other["id"])
        pay = client.post(
            f"/api/v1/bills/{other_bill['id']}/pay", headers=admin, json={"amount": "500", "pay_method": "cash"}
        ).json()["data"]["payment"]

        r = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={"payment_id": pay["id"]})
        assert r.status_code == 404

    def test_creating_receipt_requires_login(self, client, admin, base_data):
        """公开的只有读取，生成短码仍需登录，否则任何人都能给任意账单开链接。"""
        _, bill = _sign_and_bill(client, admin, base_data)
        assert client.post(f"/api/v1/bills/{bill['id']}/receipt", json={}).status_code == 401

    def test_type_label_matches_bill_list(self, client, admin, base_data):
        """同一张账单在收据页与账单列表必须是同一个说法。

        改造前这里有一份漂移的标签副本：同一张账单在列表与收据里显示成不同的说法。
        """
        lease, _ = _sign_and_bill(client, admin, base_data, start_date=TODAY.replace(day=1).isoformat())
        bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
        code = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
        public = client.get(f"/api/v1/public/receipts/{code}").json()["data"]
        assert public["bill"]["type_label"] == bill["type_label"] == "租金"

    def test_refund_receipt_exposes_out_direction(self, client, admin, base_data):
        # 固定到月初，保证按实收押金结算后有待退金额。
        with travel_to(TODAY.replace(day=5)):
            lease, _ = _sign_and_bill(client, admin, base_data, deposit="1000")
            deposit = deposit_bill_of(client, admin, lease["id"])
            assert client.post(
                f"/api/v1/bills/{deposit['id']}/pay",
                headers=admin,
                json={"amount": "1000", "pay_method": "cash"},
            ).status_code == 200
            settlement = client.post(
                f"/api/v1/leases/{lease['id']}/checkout",
                headers=admin,
                json={"compensation": "0"},
            ).json()["data"]
            assert settlement["refund_bill_pending"] is True
            refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")

            paid = client.post(
                f"/api/v1/bills/{refund['id']}/refund",
                headers=admin,
                json={"pay_method": "cash"},
            )
            assert paid.status_code == 200, paid.text
            code = client.post(f"/api/v1/bills/{refund['id']}/receipt", headers=admin, json={}).json()["data"]["code"]

            public = client.get(f"/api/v1/public/receipts/{code}").json()["data"]
            assert public["bill"]["direction"] == "out"
            assert public["bill"]["status"] == "已退"
            assert public["bill"]["is_refund"] is True
            assert public["bill"]["status_code"] == "paid"
            assert public["payments"][0]["direction"] == "out"

    def test_company_name_follows_settings(self, client, admin, base_data):
        client.put("/api/v1/config", headers=admin, json={"items": {"company_name": "某某平房公寓"}})
        _, bill = _sign_and_bill(client, admin, base_data)
        code = client.post(f"/api/v1/bills/{bill['id']}/receipt", headers=admin, json={}).json()["data"]["code"]
        assert client.get(f"/api/v1/public/receipts/{code}").json()["data"]["company_name"] == "某某平房公寓"


# ---------------- Excel 导出 ----------------
def _sheet(content: bytes):
    return load_workbook(io.BytesIO(content)).active


class TestExport:
    def test_bill_export_content(self, client, admin, base_data):
        """以前只断言了 status_code——文件里是什么、有没有串行，全没验过。"""
        lease, bill = _sign_and_bill(client, admin, base_data)
        client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "1200", "pay_method": "bank"})

        r = client.get("/api/v1/bills/export", headers=admin, params={"period": CUR_MONTH_STR})
        assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]

        ws = _sheet(r.content)
        header = [c.value for c in ws[1]]
        assert header[:6] == ["账单编号", "院落", "房间", "租客", "类型", "账期"]
        assert r.headers["x-exported-count"] == str(ws.max_row - 1)
        assert r.headers["x-total-count"] == r.headers["x-exported-count"]

        rows = {r[0]: r for r in ws.iter_rows(min_row=2, values_only=True)}
        row = rows[bill["bill_no"]]
        assert row[1] == "测试小院" and row[2] == "101" and row[3] == "张三"
        assert row[5] == CUR_MONTH_STR
        assert row[6] == bill["amount_due"], "应收金额要和接口一致"
        assert row[7] == 1200.0 and row[8] == "已收"

    def test_bill_export_respects_filter(self, client, admin, base_data):
        _sign_and_bill(client, admin, base_data)
        empty = _sheet(client.get("/api/v1/bills/export", headers=admin, params={"period": "2000-01"}).content)
        assert empty.max_row == 1, "筛选不到数据时只应有表头"

    def test_income_export_content(self, client, admin, base_data):
        """这个导出接口在改造前从未被调用过一次。"""
        _, bill = _sign_and_bill(client, admin, base_data)
        client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "1200", "pay_method": "cash"})

        r = client.get("/api/v1/reports/income/export", headers=admin, params={"months": 3})
        assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]

        ws = _sheet(r.content)
        assert [c.value for c in ws[1]] == [
            "月份", "应收", "应收账期实收", "实收(到账月)",
            "租金实收", "水电实收", "其他实收", "维修成本", "净收入",
        ]
        assert ws.max_row == 5, "3 个月 + 表头 + 合计"

        current = next(r for r in ws.iter_rows(min_row=2, values_only=True) if r[0] == CUR_MONTH_STR)
        # 账期口径与到账月口径一致（当月的账单当月收），两列都该是这笔 1200
        assert current[2] == 1200.0 and current[3] == 1200.0

        total = [c.value for c in ws[ws.max_row]]
        assert total[0] == "合计" and total[2] == 1200.0
        assert total[8] == total[3] - total[7], "净收入 = 实收 − 维修成本"

    def test_export_requires_login(self, client):
        assert client.get("/api/v1/bills/export").status_code == 401
        assert client.get("/api/v1/reports/income/export").status_code == 401
