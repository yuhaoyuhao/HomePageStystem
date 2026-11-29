# 模块依赖地图

> 生成日期：2026-11-29。本表描述当前工作树的生产代码结构，业务规则的权威归属仍以 CONTEXT.md、docs/adr/ 和 docs/audits/2026-11-29-architecture.md 为准。本文不复制规则正文。

## 统计口径

| 范围 | 文件/模块 | 去重后的内部依赖边 | 扫描方法 |
|---|---:|---:|---|
| 后端 backend/app | 87 | 515 | Python AST，包含函数体内的 import 与相对导入，忽略测试、迁移、脚本 |
| 前端 frontend/src 生产模块 | 88 | 417 | 静态与动态 ES import，去注释后解析相对路径与 @/ 别名；排除 *.spec.js、test/ 和点文件 |
| 前端 import 站点 | — | — | 491 个静态、17 个动态 specifier；其中路由懒加载 16 个页面和 1 个布局 |
| ORM | 17 张表 | — | backend/app/models/models.py 的 __tablename__，迁移与模型一致性另由 alembic check 验证 |

内部边按每个导入模块去重。未解析的第三方包、字符串拼接路径和运行时插件不计入内部边。

## 后端层次与邻接表

依赖方向的总体形状是 api → services/domain → models/core，领域纯函数只允许读取配置值或其他领域模块。utils.timez → domain.clock → core.config 是业务时钟的单向链路。

| 层 | 模块数 | 主要责任 |
|---|---:|---|
| app.core | 9 | 配置、数据库、鉴权、错误、响应和启动初始化 |
| app.domain | 14 | 纯领域规则、枚举、时钟、金额和限制 |
| app.models | 2 | SQLAlchemy Base 与 ORM 表 |
| app.schemas | 2 | 输入输出校验与 API 数据形状 |
| app.services | 33 | 用例编排、查询读模型、写入事务与锁 |
| app.api | 19 | 鉴权、参数翻译、路由装配和响应包装 |
| app.utils | 6 | 加密、Excel 文本、编号、时间和字符串 |

### app.core

| 模块 | 直接依赖的 app.* 模块 |
|---|---|
| app.core | — |
| app.core.config | — |
| app.core.database | app.core.config |
| app.core.deps | app.core.database, app.core.errors, app.core.security, app.domain.clock, app.models.models |
| app.core.errors | — |
| app.core.init_db | app.core.config, app.core.database, app.core.security, app.domain.business_parameters, app.models.models |
| app.core.logging | app.core.config |
| app.core.response | — |
| app.core.security | app.core.config |

### app.domain

| 模块 | 直接依赖的 app.* 模块 |
|---|---|
| app.domain | — |
| app.domain.bill_kind | app.domain.charges |
| app.domain.business_parameters | — |
| app.domain.charges | — |
| app.domain.clock | app.core.config |
| app.domain.enums | — |
| app.domain.floor_plan | — |
| app.domain.ledger_keys | — |
| app.domain.limits | — |
| app.domain.occupancy | — |
| app.domain.overdue | app.domain.bill_kind |
| app.domain.overpaid | app.domain.charges |
| app.domain.periods | app.domain.charges |
| app.domain.succession | — |

### app.models

| 模块 | 直接依赖的 app.* 模块 |
|---|---|
| app.models | — |
| app.models.models | app.core.database, app.domain.limits |

### app.schemas

| 模块 | 直接依赖的 app.* 模块 |
|---|---|
| app.schemas | — |
| app.schemas.schemas | app.domain.bill_kind, app.domain.charges, app.domain.enums, app.domain.limits, app.domain.periods |

### app.services

| 模块 | 直接依赖的 app.* 模块 |
|---|---|
| app.services | — |
| app.services.audit | app.models.models, app.utils.timez |
| app.services.bill_presentation | app.domain.bill_kind, app.domain.charges, app.domain.enums, app.domain.overdue, app.utils.timez |
| app.services.bill_service | app.core.errors, app.domain.bill_kind, app.domain.charges, app.domain.enums, app.domain.limits, app.domain.periods, app.models.models, app.services.audit, app.services.bill_state, app.services.locks, app.services.occupancy, app.services.overdue, app.services.water_fee, app.utils.seq, app.utils.text |
| app.services.bill_state | app.domain.charges, app.models.models, app.utils.timez |
| app.services.deposit_settlement | app.domain.bill_kind, app.domain.charges, app.domain.ledger_keys, app.domain.limits, app.domain.occupancy, app.domain.overpaid, app.domain.succession, app.models.models, app.services.ledger, app.services.locks, app.services.payment_service, app.utils.text, app.utils.timez |
| app.services.household_account | app.domain.charges, app.models.models, app.services.deposit_settlement, app.services.income |
| app.services.import_service | app.core.config, app.core.errors, app.domain.charges, app.domain.enums, app.domain.limits, app.domain.occupancy, app.domain.periods, app.models.models, app.services.lease_creation, app.utils.crypto, app.utils.timez |
| app.services.income | app.domain.bill_kind, app.domain.charges, app.domain.overpaid, app.models.models, app.services.ledger |
| app.services.invariants | app.core.config, app.domain.bill_kind, app.domain.charges, app.domain.enums, app.domain.occupancy, app.domain.overdue, app.models.models, app.services.audit, app.services.bill_service, app.services.deposit_settlement, app.services.income, app.services.overdue, app.utils.timez |
| app.services.lease_checkout | app.core.errors, app.domain.bill_kind, app.domain.charges, app.domain.clock, app.domain.enums, app.domain.overdue, app.domain.periods, app.models.models, app.services.bill_service, app.services.bill_state, app.services.deposit_settlement, app.services.income, app.services.locks, app.services.meter_chain, app.services.occupancy, app.services.payment_service, app.services.succession, app.services.utility_billing, app.services.water_fee, app.utils.text |
| app.services.lease_creation | app.core.errors, app.domain.bill_kind, app.domain.charges, app.domain.enums, app.domain.limits, app.domain.occupancy, app.domain.periods, app.domain.succession, app.models.models, app.services.bill_service, app.services.bill_state, app.services.deposit_settlement, app.services.locks, app.services.meter_chain, app.services.occupancy, app.services.overstay, app.services.settings, app.services.succession, app.services.utility_billing, app.utils.seq, app.utils.text, app.utils.timez |
| app.services.lease_lifecycle | app.core.errors, app.domain.clock, app.models.models, app.services.lease_write_lock, app.services.locks, app.services.occupancy, app.services.overstay, app.services.settings, app.services.succession, app.utils.text |
| app.services.lease_presentation | app.domain.charges, app.domain.enums, app.domain.occupancy, app.domain.periods, app.models.models, app.services.bill_service, app.services.deposit_settlement, app.services.overdue, app.services.succession, app.services.utility_billing |
| app.services.lease_write_lock | app.core.errors |
| app.services.ledger | app.domain.ledger_keys |
| app.services.locks | app.core.errors, app.models.models, app.services.lease_write_lock |
| app.services.meter_chain | app.domain.occupancy, app.domain.periods, app.models.models, app.services.locks |
| app.services.occupancy | app.domain.enums, app.domain.occupancy, app.models.models |
| app.services.ordinary_refund | app.domain.charges, app.domain.limits |
| app.services.overdue | app.domain.bill_kind, app.domain.overdue, app.models.models |
| app.services.overstay | app.domain.bill_kind, app.domain.charges, app.domain.periods, app.models.models, app.services.bill_service, app.services.bill_state, app.services.deposit_settlement, app.services.locks, app.utils.text |
| app.services.payment_service | app.core.config, app.core.errors, app.domain.bill_kind, app.domain.charges, app.domain.enums, app.domain.ledger_keys, app.domain.occupancy, app.domain.overdue, app.models.models, app.services.bill_state, app.services.income, app.services.ledger, app.services.locks, app.services.ordinary_refund, app.utils.seq, app.utils.timez |
| app.services.receipt_service | app.core.errors, app.domain.bill_kind, app.domain.business_parameters, app.domain.charges, app.domain.enums, app.models.models, app.services.audit, app.services.bill_presentation, app.services.ledger, app.services.locks, app.utils.timez |
| app.services.refund_adjustment | app.core.errors, app.domain.bill_kind, app.domain.charges, app.domain.ledger_keys, app.models.models, app.services.bill_service, app.services.bill_state, app.services.deposit_settlement, app.services.ledger, app.services.payment_service, app.utils.text |
| app.services.repair_billing | app.core.errors, app.domain.charges, app.models.models, app.services.audit, app.services.bill_service, app.services.locks, app.utils.timez |
| app.services.room_status_history | app.domain.occupancy, app.models.models, app.utils.timez |
| app.services.settings | app.domain.business_parameters, app.domain.charges, app.domain.overdue, app.models.models, app.utils.timez |
| app.services.succession | app.domain.enums, app.domain.occupancy, app.domain.succession, app.models.models |
| app.services.tenant_registry | app.core.errors, app.models.models, app.utils.crypto |
| app.services.utility_billing | app.core.errors, app.domain.bill_kind, app.domain.charges, app.domain.enums, app.domain.limits, app.domain.overdue, app.domain.periods, app.models.models, app.services.bill_state, app.services.locks, app.services.meter_chain, app.services.water_fee, app.utils.text |
| app.services.water_fee | app.core.errors, app.domain.charges, app.domain.limits, app.domain.occupancy, app.domain.periods, app.models.models, app.services.locks, app.services.meter_chain, app.services.settings |
| app.services.workbench | app.domain.charges, app.domain.enums, app.models.models, app.services.income, app.services.overdue, app.services.succession |

### app.api

| 模块 | 直接依赖的 app.* 模块 |
|---|---|
| app.api | — |
| app.api.deps | app.core.database, app.core.deps, app.domain.clock, app.services.lease_lifecycle |
| app.api.router | app.api.deps, app.api.v1.auth, app.api.v1.bills, app.api.v1.courtyards, app.api.v1.dashboard, app.api.v1.imports, app.api.v1.leases, app.api.v1.meta, app.api.v1.meters, app.api.v1.receipts, app.api.v1.repairs, app.api.v1.reports, app.api.v1.rooms, app.api.v1.system, app.api.v1.tenants, app.api.v1.water_charges |
| app.api.v1 | — |
| app.api.v1.auth | app.core.config, app.core.database, app.core.deps, app.core.errors, app.core.response, app.core.security, app.models.models, app.schemas.schemas, app.services.audit, app.services.locks, app.utils.timez |
| app.api.v1.bills | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.bill_kind, app.domain.charges, app.domain.clock, app.domain.enums, app.domain.occupancy, app.domain.periods, app.models.models, app.schemas.schemas, app.services.audit, app.services.bill_presentation, app.services.bill_service, app.services.income, app.services.lease_lifecycle, app.services.lease_write_lock, app.services.locks, app.services.overdue, app.services.payment_service, app.services.refund_adjustment, app.services.settings, app.services.utility_billing, app.utils.excel, app.utils.text, app.utils.timez |
| app.api.v1.courtyards | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.floor_plan, app.models.models, app.schemas.schemas, app.services.audit |
| app.api.v1.dashboard | app.core.database, app.core.deps, app.core.response, app.domain.charges, app.domain.limits, app.domain.overdue, app.domain.periods, app.services.deposit_settlement, app.services.income, app.services.invariants, app.services.settings, app.services.utility_billing, app.services.workbench, app.utils.timez |
| app.api.v1.imports | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.limits, app.models.models, app.services.audit, app.services.import_service, app.services.lease_creation, app.services.lease_write_lock, app.services.locks, app.services.tenant_registry, app.utils.timez |
| app.api.v1.leases | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.clock, app.domain.enums, app.models.models, app.schemas.schemas, app.services.audit, app.services.bill_presentation, app.services.lease_checkout, app.services.lease_creation, app.services.lease_lifecycle, app.services.lease_presentation, app.services.lease_write_lock, app.services.locks, app.services.settings, app.services.succession, app.services.tenant_registry, app.utils.crypto, app.utils.text, app.utils.timez |
| app.api.v1.meta | app.core.deps, app.core.response, app.domain.bill_kind, app.domain.charges, app.domain.enums |
| app.api.v1.meters | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.periods, app.models.models, app.schemas.schemas, app.services.audit, app.services.lease_write_lock, app.services.locks, app.services.meter_chain, app.services.utility_billing, app.services.water_fee, app.utils.timez |
| app.api.v1.receipts | app.core.database, app.core.deps, app.core.response, app.services.audit, app.services.receipt_service |
| app.api.v1.repairs | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.charges, app.domain.enums, app.models.models, app.schemas.schemas, app.services.audit, app.services.lease_write_lock, app.services.occupancy, app.services.repair_billing, app.utils.seq, app.utils.text, app.utils.timez |
| app.api.v1.reports | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.bill_kind, app.domain.charges, app.domain.enums, app.domain.periods, app.models.models, app.services.deposit_settlement, app.services.income, app.services.room_status_history, app.utils.timez |
| app.api.v1.rooms | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.enums, app.domain.occupancy, app.models.models, app.schemas.schemas, app.services.audit, app.services.bill_presentation, app.services.household_account, app.services.lease_presentation, app.services.locks, app.services.meter_chain, app.services.occupancy, app.services.overdue, app.services.room_status_history, app.services.settings, app.services.succession, app.services.utility_billing, app.utils.text, app.utils.timez |
| app.api.v1.system | app.core.config, app.core.database, app.core.deps, app.core.errors, app.core.response, app.core.security, app.domain.business_parameters, app.domain.enums, app.domain.limits, app.models.models, app.schemas.schemas, app.services.audit, app.services.invariants, app.services.lease_creation, app.services.lease_lifecycle, app.services.lease_write_lock, app.services.locks, app.services.occupancy, app.services.settings, app.utils.timez |
| app.api.v1.tenants | app.core.database, app.core.deps, app.core.errors, app.core.response, app.domain.enums, app.domain.occupancy, app.models.models, app.schemas.schemas, app.services.audit, app.services.lease_presentation, app.services.occupancy, app.services.tenant_registry, app.utils.crypto, app.utils.text |
| app.api.v1.water_charges | app.core.database, app.core.deps, app.core.errors, app.core.response, app.models.models, app.schemas.schemas, app.services.audit, app.services.lease_write_lock, app.services.locks, app.services.utility_billing, app.services.water_fee |

### app.utils

| 模块 | 直接依赖的 app.* 模块 |
|---|---|
| app.utils | — |
| app.utils.crypto | app.core.config |
| app.utils.excel | — |
| app.utils.seq | app.utils.timez |
| app.utils.text | — |
| app.utils.timez | app.domain.clock |

### app.main 与包入口

| 模块 | 直接依赖的 app.* 模块 |
|---|---|
| app | — |
| app.main | app.api.router, app.api.v1.receipts, app.core.config, app.core.database, app.core.init_db, app.core.logging |

### 后端第三方入口

| 导入族 | 导入站点数（粗粒度） |
|---|---:|
| sqlalchemy | 147 |
| fastapi | 76 |
| datetime | 60 |
| decimal | 35 |
| typing | 15 |
| pydantic | 8 |
| dataclasses | 7 |
| openpyxl | 4 |
| logging | 4 |
| jose | 3 |
| io | 3 |
| urllib | 3 |
| re | 3 |
| collections | 3 |
| time | 3 |
| contextlib | 3 |
| secrets | 2 |
| calendar | 2 |
| json | 2 |
| uuid | 2 |
| pathlib | 2 |
| pydantic_settings | 2 |
| os | 2 |
| alembic | 2 |
| contextvars | 2 |
| hashlib | 2 |
| hmac | 2 |
| zoneinfo | 1 |
| sys | 1 |
| bcrypt | 1 |
| starlette | 1 |
| pydantic_core | 1 |
| zipfile | 1 |
| threading | 1 |
| base64 | 1 |
| cryptography | 1 |

第三方版本来源是 backend/requirements.txt 与 requirements-dev.txt。运行时关键族包括 FastAPI/Uvicorn、SQLAlchemy/Alembic/PyMySQL、Pydantic、python-jose/bcrypt/cryptography、openpyxl、tzdata。

## 前端层次与邻接表

入口链路为 main.js → router/App → views → components/composables → api/stores/utils。页面路由使用动态 import，stores/user 持有登录态，stores/meta 持有枚举、院落和业务参数，stores/app 持有本机界面偏好。

### src/api

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/api/request.js | src/services/feedback.js |
| src/api/index.js | src/api/request.js |

### src/components

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/components/PaymentDrawer.vue | src/api/index.js, src/api/request.js, src/components/ReceiptShareDialog.vue, src/components/ui/AmountValue.vue, src/components/ui/ChargeBreakdown.vue, src/components/ui/DialogPanel.vue, src/components/ui/LoadState.vue, src/services/feedback.js, src/stores/app.js, src/stores/user.js, src/utils/collect.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/idempotency.js |
| src/components/IntegrityAlert.vue | src/api/index.js, src/components/ui/DialogPanel.vue, src/components/ui/ListPagination.vue, src/stores/user.js, src/utils/integrityLinks.js |
| src/components/CommandPalette.vue | src/api/index.js, src/components/ui/DialogPanel.vue, src/stores/user.js, src/utils/commands.js, src/utils/highlight.js, src/utils/keyboard.js |
| src/components/CheckoutOffsetBills.vue | src/utils/format.js |
| src/components/ReceiptShareDialog.vue | src/components/ui/DialogPanel.vue, src/services/feedback.js |
| src/components/CheckoutDialog.vue | src/api/index.js, src/components/CheckoutOffsetBills.vue, src/components/ui/AmountValue.vue, src/components/ui/DialogPanel.vue, src/components/ui/RollingNumber.vue, src/services/feedback.js, src/stores/meta.js, src/stores/user.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/headcount.js, src/utils/meterMoney.js |
| src/components/FloorDetail.vue | — |
| src/components/FloorLayoutEditor.vue | — |
| src/components/RenewDialog.vue | src/api/index.js, src/components/ui/DialogPanel.vue, src/services/feedback.js, src/stores/meta.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/headcount.js, src/utils/leaseTerm.js |
| src/components/ui/RoomCode.vue | — |
| src/components/ui/LoadState.vue | — |
| src/components/ui/PageHeader.vue | — |
| src/components/ui/BrandLogo.vue | src/components/ui/CourtyardMark.vue |
| src/components/ui/SectionTabs.vue | src/utils/motion.js |
| src/components/ui/StatusBadge.vue | — |
| src/components/ui/DialogPanel.vue | src/services/feedback.js |
| src/components/ui/FeedbackHost.vue | src/components/ui/DialogPanel.vue, src/services/feedback.js, src/stores/user.js |
| src/components/ui/DataTable.vue | — |
| src/components/ui/FilterTabs.vue | src/utils/motion.js |
| src/components/ui/StateMarker.vue | — |
| src/components/ui/RollingNumber.vue | — |
| src/components/ui/ChargeBreakdown.vue | src/components/ui/AmountValue.vue, src/utils/format.js |
| src/components/ui/ListPagination.vue | — |
| src/components/ui/CourtyardMark.vue | — |
| src/components/ui/PeriodInput.vue | src/services/feedback.js, src/utils/format.js, src/utils/keyboard.js |
| src/components/ui/AmountValue.vue | src/utils/format.js |
| src/components/meter/MeterMobileRow.vue | src/components/meter/MeterReadingInput.vue, src/components/ui/AmountValue.vue, src/utils/meterMoney.js |
| src/components/meter/MeterReadingInput.vue | src/utils/meterReading.js |
| src/components/meter/MeterRowStatus.vue | src/components/ui/StateMarker.vue, src/utils/meterMoney.js, src/utils/meterReading.js, src/utils/meterWater.js |
| src/components/meter/MeterWaterInput.vue | src/utils/format.js, src/utils/headcount.js, src/utils/meterWater.js |

### src/composables

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/composables/useOrdinaryRefund.js | src/api/index.js, src/api/request.js, src/services/feedback.js, src/utils/collect.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/idempotency.js |
| src/composables/useReceiptShare.js | src/api/index.js, src/api/request.js, src/services/feedback.js |
| src/composables/useLeaseCancel.js | src/api/index.js, src/services/feedback.js, src/stores/user.js |
| src/composables/useListPage.js | src/utils/routeQuery.js |
| src/composables/useDragReorder.js | src/utils/motion.js |
| src/composables/useDepositRefund.js | src/api/index.js, src/services/feedback.js, src/utils/collect.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/idempotency.js |
| src/composables/useTabCharts.js | src/utils/echarts.js |
| src/composables/useBillEdit.js | src/api/index.js, src/services/feedback.js, src/utils/formSnapshot.js, src/utils/format.js |

### src/layout

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/layout/MainLayout.vue | src/api/index.js, src/components/CommandPalette.vue, src/components/ui/BrandLogo.vue, src/components/ui/DialogPanel.vue, src/services/feedback.js, src/stores/app.js, src/stores/meta.js, src/stores/user.js, src/utils/commands.js, src/utils/motion.js, src/utils/theme.js |

### src/router

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/router/index.js | src/layout/MainLayout.vue, src/stores/user.js, src/views/BillList.vue, src/views/Home.vue, src/views/LeaseCreate.vue, src/views/LeaseDetail.vue, src/views/LeaseList.vue, src/views/Login.vue, src/views/MeterSheet.vue, src/views/MonthlyTasks.vue, src/views/Receipt.vue, src/views/RepairList.vue, src/views/Reports.vue, src/views/RoomBoard.vue, src/views/RoomDetail.vue, src/views/RoomManage.vue, src/views/System.vue, src/views/TenantList.vue |

### src/services

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/services/feedback.js | — |

### src/stores

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/stores/user.js | src/api/index.js, src/stores/storage.js |
| src/stores/meta.js | src/api/index.js, src/services/feedback.js, src/utils/format.js |
| src/stores/app.js | src/stores/storage.js |
| src/stores/storage.js | — |

### src/utils

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/utils/download.js | — |
| src/utils/formSnapshot.js | — |
| src/utils/idempotency.js | — |
| src/utils/meterWater.js | src/utils/format.js, src/utils/headcount.js, src/utils/meterMoney.js |
| src/utils/format.js | — |
| src/utils/echarts.js | — |
| src/utils/collect.js | src/utils/format.js |
| src/utils/options.js | — |
| src/utils/meterMoney.js | — |
| src/utils/unsaved.js | — |
| src/utils/theme.js | — |
| src/utils/leaseTerm.js | — |
| src/utils/headcount.js | src/stores/meta.js |
| src/utils/highlight.js | — |
| src/utils/keyboard.js | — |
| src/utils/routeQuery.js | — |
| src/utils/commands.js | — |
| src/utils/monthlyTasks.js | src/utils/format.js |
| src/utils/meterReading.js | — |
| src/utils/integrityLinks.js | — |
| src/utils/motion.js | — |

### src/views

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/views/MeterSheet.vue | src/api/index.js, src/api/request.js, src/components/meter/MeterMobileRow.vue, src/components/meter/MeterReadingInput.vue, src/components/meter/MeterRowStatus.vue, src/components/meter/MeterWaterInput.vue, src/components/ui/AmountValue.vue, src/components/ui/DataTable.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/PeriodInput.vue, src/components/ui/RoomCode.vue, src/components/ui/StateMarker.vue, src/composables/useDragReorder.js, src/services/feedback.js, src/stores/app.js, src/stores/meta.js, src/utils/format.js, src/utils/meterMoney.js, src/utils/meterReading.js, src/utils/meterWater.js, src/utils/motion.js, src/utils/options.js, src/utils/routeQuery.js, src/utils/unsaved.js |
| src/views/Reports.vue | src/api/index.js, src/components/ui/AmountValue.vue, src/components/ui/DataTable.vue, src/components/ui/FilterTabs.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/RoomCode.vue, src/components/ui/StatusBadge.vue, src/composables/useTabCharts.js, src/stores/meta.js, src/stores/user.js, src/utils/download.js, src/utils/echarts.js, src/utils/format.js, src/utils/options.js, src/utils/routeQuery.js |
| src/views/BillList.vue | src/api/index.js, src/components/PaymentDrawer.vue, src/components/ReceiptShareDialog.vue, src/components/ui/AmountValue.vue, src/components/ui/ChargeBreakdown.vue, src/components/ui/DataTable.vue, src/components/ui/DialogPanel.vue, src/components/ui/FilterTabs.vue, src/components/ui/ListPagination.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/PeriodInput.vue, src/components/ui/RoomCode.vue, src/components/ui/StatusBadge.vue, src/composables/useBillEdit.js, src/composables/useDepositRefund.js, src/composables/useListPage.js, src/composables/useOrdinaryRefund.js, src/composables/useReceiptShare.js, src/services/feedback.js, src/stores/meta.js, src/stores/user.js, src/utils/download.js, src/utils/format.js, src/utils/keyboard.js, src/utils/motion.js, src/utils/options.js, src/utils/routeQuery.js |
| src/views/Dashboard.vue | src/api/index.js, src/components/IntegrityAlert.vue, src/components/ui/FilterTabs.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/PeriodInput.vue, src/components/ui/RollingNumber.vue, src/stores/app.js, src/utils/echarts.js, src/utils/format.js, src/utils/motion.js |
| src/views/Login.vue | src/api/index.js, src/components/ui/BrandLogo.vue, src/services/feedback.js, src/stores/meta.js, src/stores/user.js |
| src/views/LeaseDetail.vue | src/api/index.js, src/components/CheckoutDialog.vue, src/components/PaymentDrawer.vue, src/components/RenewDialog.vue, src/components/ui/AmountValue.vue, src/components/ui/DataTable.vue, src/components/ui/DialogPanel.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/SectionTabs.vue, src/components/ui/StatusBadge.vue, src/composables/useLeaseCancel.js, src/services/feedback.js, src/stores/meta.js, src/stores/user.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/headcount.js, src/utils/meterMoney.js |
| src/views/Home.vue | src/stores/app.js, src/views/Dashboard.vue, src/views/SimpleHome.vue |
| src/views/Receipt.vue | src/api/index.js, src/components/ui/AmountValue.vue, src/components/ui/BrandLogo.vue, src/components/ui/LoadState.vue, src/stores/user.js, src/utils/format.js |
| src/views/System.vue | src/api/index.js, src/api/request.js, src/components/ui/DataTable.vue, src/components/ui/DialogPanel.vue, src/components/ui/ListPagination.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/SectionTabs.vue, src/components/ui/StatusBadge.vue, src/composables/useListPage.js, src/services/feedback.js, src/stores/meta.js, src/stores/user.js, src/utils/download.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/integrityLinks.js, src/utils/motion.js, src/utils/unsaved.js |
| src/views/LeaseList.vue | src/api/index.js, src/components/CheckoutDialog.vue, src/components/RenewDialog.vue, src/components/ui/AmountValue.vue, src/components/ui/DataTable.vue, src/components/ui/DialogPanel.vue, src/components/ui/FilterTabs.vue, src/components/ui/ListPagination.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/RollingNumber.vue, src/components/ui/RoomCode.vue, src/components/ui/StatusBadge.vue, src/composables/useLeaseCancel.js, src/composables/useListPage.js, src/stores/meta.js, src/utils/format.js, src/utils/keyboard.js, src/utils/motion.js, src/utils/options.js, src/utils/routeQuery.js |
| src/views/TenantList.vue | src/api/index.js, src/components/ui/DataTable.vue, src/components/ui/DialogPanel.vue, src/components/ui/FilterTabs.vue, src/components/ui/ListPagination.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/RoomCode.vue, src/components/ui/SectionTabs.vue, src/components/ui/StatusBadge.vue, src/composables/useListPage.js, src/services/feedback.js, src/stores/user.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/keyboard.js |
| src/views/SimpleHome.vue | src/api/index.js, src/components/IntegrityAlert.vue, src/components/PaymentDrawer.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/stores/meta.js, src/utils/format.js, src/utils/monthlyTasks.js, src/utils/motion.js |
| src/views/RepairList.vue | src/api/index.js, src/components/ui/AmountValue.vue, src/components/ui/DataTable.vue, src/components/ui/DialogPanel.vue, src/components/ui/FilterTabs.vue, src/components/ui/ListPagination.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/RoomCode.vue, src/components/ui/SectionTabs.vue, src/components/ui/StatusBadge.vue, src/composables/useListPage.js, src/services/feedback.js, src/stores/meta.js, src/stores/user.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/keyboard.js, src/utils/motion.js, src/utils/options.js, src/utils/routeQuery.js |
| src/views/LeaseCreate.vue | src/api/index.js, src/components/ui/DialogPanel.vue, src/components/ui/ListPagination.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/services/feedback.js, src/stores/meta.js, src/utils/format.js, src/utils/headcount.js, src/utils/leaseTerm.js, src/utils/meterMoney.js, src/utils/options.js, src/utils/unsaved.js |
| src/views/RoomManage.vue | src/api/index.js, src/components/FloorLayoutEditor.vue, src/components/ui/AmountValue.vue, src/components/ui/CourtyardMark.vue, src/components/ui/DataTable.vue, src/components/ui/DialogPanel.vue, src/components/ui/ListPagination.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/RoomCode.vue, src/components/ui/StateMarker.vue, src/components/ui/StatusBadge.vue, src/services/feedback.js, src/stores/meta.js, src/stores/user.js, src/utils/formSnapshot.js, src/utils/format.js, src/utils/motion.js |
| src/views/RoomBoard.vue | src/api/index.js, src/components/FloorDetail.vue, src/components/PaymentDrawer.vue, src/components/ui/DialogPanel.vue, src/components/ui/FilterTabs.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/RollingNumber.vue, src/components/ui/SectionTabs.vue, src/stores/meta.js, src/utils/format.js, src/utils/routeQuery.js |
| src/views/RoomDetail.vue | src/api/index.js, src/components/PaymentDrawer.vue, src/components/ui/AmountValue.vue, src/components/ui/DataTable.vue, src/components/ui/DialogPanel.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/RoomCode.vue, src/components/ui/SectionTabs.vue, src/components/ui/StatusBadge.vue, src/utils/format.js |
| src/views/MonthlyTasks.vue | src/api/index.js, src/components/PaymentDrawer.vue, src/components/ui/AmountValue.vue, src/components/ui/LoadState.vue, src/components/ui/PageHeader.vue, src/components/ui/PeriodInput.vue, src/components/ui/RollingNumber.vue, src/components/ui/RoomCode.vue, src/services/feedback.js, src/stores/user.js, src/utils/collect.js, src/utils/format.js, src/utils/monthlyTasks.js, src/utils/motion.js |

### 前端根入口

| 模块 | 直接依赖的生产模块 |
|---|---|
| src/App.vue | src/components/ui/FeedbackHost.vue, src/stores/app.js |
| src/main.js | src/App.vue, src/api/request.js, src/router/index.js, src/services/feedback.js, src/stores/meta.js, src/stores/user.js, src/utils/unsaved.js |

### 前端第三方入口

| 导入族 | 导入站点数 |
|---|---:|
| vue | 52 |
| vue-router | 21 |
| @nuxt/ui | 7 |
| pinia | 4 |
| echarts | 4 |
| virtual:pwa-register | 1 |
| axios | 1 |

第三方版本来源是 frontend/package.json 和 package-lock.json。运行时直接依赖包含 Vue、Vue Router、Pinia、Axios、Nuxt UI、ECharts；Vite、Vitest、Vue Test Utils、ESLint 和 PWA 插件属于开发/构建链。

## ORM 表与关系锚点

| ORM 类 | 表 | 关键关系/外键 |
|---|---|---|
| SysUser | sys_user | 权限主体；OperationLog.user_id、operator_id 等保留审计来源，不建立 ORM 级联 |
| Courtyard | courtyard | 1:N Room.courtyard_id |
| Room | room | N:1 Courtyard；1:N Lease、RoomStatusHistory；被 Bill、MeterReading、WaterCharge、RepairOrder 以 room_id 引用 |
| RoomStatusHistory | room_status_history | N:1 Room |
| Tenant | tenant | 1:N Lease |
| Lease | lease | N:1 Room、Tenant；1:N Bill；MeterReading、WaterCharge、RepairOrder 可带 lease_id |
| Bill | bill | N:1 Lease、Room；1:N PaymentRecord；自引用 refund_source_bill_id |
| MeterReading | meter_reading | N:1 Room；可选 N:1 Lease |
| WaterCharge | water_charge | N:1 Room、Lease；(lease_id,billing_month) 唯一 |
| PaymentRecord | payment_record | N:1 Bill；自引用 refund_of_payment_id；carry_source_bill_id 指向 Bill |
| IncomeAdjustment | income_adjustment | N:1 Bill |
| RepairOrder | repair_order | N:1 Room；可选 lease_id；bill_id 记录维修费账单但不建外键 |
| OperationLog | operation_log | user_id 记录操作者，不建外键以支持审计留存 |
| SysConfig | sys_config | 业务参数 key/value |
| SysState | sys_state | 程序内部状态 key/value，与 SysConfig 分离 |
| SysSequence | sys_sequence | 单据编号序列 key/last_no |
| Receipt | receipt | N:1 Bill；自引用 replacement_id；payment_id 记录目标流水 |

## 动态路径、测试与生成资产

- 后端 AST 没有发现 importlib.import_module 或 __import__ 形式的字符串模块加载。函数体内的普通导入已纳入图。
- 前端 17 个路由懒加载是已解析的动态边，包含 16 个页面和 1 个布局；useTabCharts.js 的 JSDoc 类型导入不计入动态边。491 个静态 specifier 中 1 个是 main.js 的 CSS 资产导入，资产不进入内部边。Vite 插件、Nuxt UI 自动解析和 PWA 生成的 dist/ 资产不属于生产源码邻接表。
- backend/tests/、backend/tests_functional/、frontend/src/**/*.spec.js、docs/、Alembic 迁移、seed/清理脚本和 Docker/CI 文件不进入生产图。它们通过测试、构建和部署链连接到生产图，不能被这张图误读成运行时依赖。
- ORM 关系只记录模型声明和外键锚点；锁、事务、账务口径、状态推进等运行时约束不由 ORM 图推导，按 ADR 与服务所有者执行。

## 可重复生成与验收

1. 在 `backend/` 目录运行 `python -m pytest tests/test_module_dependencies.py -q` 检查边界。以下命令使用同一解析器导出邻接表。

   ```bash
   PYTHONPATH=tests python - <<'PY'
   from graphlib import TopologicalSorter
   from pathlib import Path
   from test_module_dependencies import imports

   app = Path('app')
   modules = {
       '.'.join(path.relative_to(app.parent).with_suffix('').parts).removesuffix('.__init__'): path
       for path in app.rglob('*.py')
   }
   graph = {}
   for name, path in sorted(modules.items()):
       package = name if path.name == '__init__.py' else name.rpartition('.')[0]
       deps = set(imports(path.read_text(encoding='utf-8'), package, modules)) & modules.keys()
       graph[name] = deps - {name}
       print(name + ' -> ' + (', '.join(sorted(graph[name])) or '—'))
   TopologicalSorter(graph).prepare()
   print(len(graph), 'modules,', sum(map(len, graph.values())), 'edges')
   PY
   ```

2. 前端在 frontend/ 下运行 npm run check:module-graph -- --markdown 导出完整邻接表。默认的 npm run check:module-graph 只输出计数，同时检查解析错误、未解析本地模块和环，并在环上返回非零；npx vitest run src/utils/moduleGraph.spec.js 用带 Vue 模板动态 import 和 re-export 的两文件样例持续验证环门禁。npm run build 已包含这道门禁和该回归。
3. `npm run build` 同时检查 Vue 模板绑定、ESLint 脚本变量、组件栈、设计令牌、对比度，并执行测试及 Vite 构建。
4. 要更新本表的邻接行，保存上述两个命令的模块数、边数和未解析路径说明，并同步刷新日期。不要手工增删规则所有者或 ORM 关系。
5. 生成后用 git diff --check 检查文档格式，并复核 docs/adr/0008-one-owner-per-rule.md 的导入边界是否仍然一致。

## 当前结构的治理提示

- 生产图目前后端和前端内部导入均可拓扑排序。新增模块应从相应层入口接入，避免路由直接复制服务规则。
- 高扇入节点是前端 utils/format.js、api/index.js、stores/meta.js 与后端 core.deps、domain.charges、services.locks。它们是稳定契约候选，修改前应优先补契约测试，避免把共享模块变成浅转发层。
- 依赖数量是复杂度信号，不是合并目标。删除边、删除副本和收窄公开接口优先于为了表格好看而搬目录。
