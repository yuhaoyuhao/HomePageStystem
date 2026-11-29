import logging
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 模板/占位密钥：出现在生产环境即视为未配置。
# 前缀命中同样算弱密钥——项目自带的 dev/example 值格式会变，认前缀比枚举可靠。
INSECURE_SECRETS = {
    "rental-system-jwt-secret-please-change-in-production",
    "rental-aes-key-please-change-in-production",
    "please-change-to-a-long-random-string",
    "change-me-to-a-long-random-string",
    "change-me-to-another-random-string",
}
INSECURE_SECRET_PREFIXES = ("rental-dev-", "dev-only-", "change-me", "please-change")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "平房租房管理系统"
    # 业务时区：账期/应缴日/逾期/单据编号全部按此时区计算
    TIMEZONE: str = "Asia/Shanghai"
    # 兜底连本机 mysqld(3306)；实际以 .env 为准，生产环境必须用 .env 覆盖
    DATABASE_URL: str = "mysql+pymysql://rental:rental123@127.0.0.1:3306/rental_system?charset=utf8mb4"
    JWT_SECRET: str = "rental-system-jwt-secret-please-change-in-production"
    # 只使用共享秘密的 HS256；禁止通过环境变量切换到非对称算法，避免公钥/HMAC 混淆。
    JWT_ALGORITHM: Literal["HS256"] = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 720
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    # 用于身份证号等敏感字段加密(Fernet，密钥由该字符串派生)
    AES_KEY: str = "rental-aes-key-please-change-in-production"
    UPLOAD_DIR: str = "uploads"
    UPLOAD_MAX_MB: int = 10
    # Excel 导入的独立上限：导入要把整个文件解压解析一遍，比图片上传重得多，
    # 且 xlsx 是 zip，体积小也能解出巨量内容（见 import_service 的护栏）
    IMPORT_MAX_MB: int = 2
    # 合同扫描件的免头下载链接有效期：<img>/<a> 带不了 Authorization 头，
    # 改用短期签名 URL，避免把长效 access token 拼进查询参数（会落进访问日志与浏览器历史）
    FILE_SIGN_TTL_SECONDS: int = 600
    # 登录失败锁定：连续 N 次失败锁定 M 分钟
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_LOCK_MINUTES: int = 15
    # bcrypt 成本因子：生产保持 12。测试把它降到 4（bcrypt 允许的最小值），
    # 否则每个用例建管理员、登录、改密要做 5 次 0.19 秒的哈希，占掉全量测试一半以上的时间。
    # 已存的哈希自带轮数，改这个值不影响旧密码校验。
    BCRYPT_ROUNDS: int = Field(default=12, ge=4, le=31)
    # 工作台自检结果的缓存秒数：工作台每次刷新都跑一遍全量自检（全表扫合同、建押金索引），
    # 每人每次刷新都付这份开销（B-20）。0 = 不缓存（测试用）；管理员「重新检查」会刷新缓存
    INTEGRITY_CACHE_SECONDS: int = 60
    # 生产模式：拒绝以默认密钥启动，并关闭接口文档
    ENV: str = "dev"
    LOG_LEVEL: str = "INFO"
    # 每个 worker 各自持有一份连接池，池子大小要按 worker 数分摊，
    # 否则 N 个 worker × 30 条连接很容易顶到 MySQL 的 max_connections
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10

    @property
    def is_prod(self) -> bool:
        return self.ENV.lower() in ("prod", "production")


settings = Settings()


def business_timezone() -> ZoneInfo:
    """按当前 TIMEZONE 取时区。ZoneInfo 自带缓存，配置错误在启动时暴露。"""
    try:
        return ZoneInfo(settings.TIMEZONE)
    except (KeyError, ValueError) as exc:
        raise RuntimeError(f"无法加载业务时区 {settings.TIMEZONE!r}，请检查 TIMEZONE 配置或安装 tzdata") from exc


def check_secrets() -> None:
    """生产环境不允许沿用模板/开发密钥；开发环境只告警。"""
    def is_weak(name: str) -> bool:
        value = getattr(settings, name)
        return (
            value in INSECURE_SECRETS
            or len(value) < 16
            or value.startswith(INSECURE_SECRET_PREFIXES)
        )

    weak = [name for name in ("JWT_SECRET", "AES_KEY") if is_weak(name)]
    if not weak:
        return
    message = (
        f"[安全] {', '.join(weak)} 仍是默认/过短的值。"
        " 请设置环境变量后再启动（生成方式：python3 -c \"import secrets;print(secrets.token_hex(32))\"）。"
    )
    if settings.is_prod:
        raise RuntimeError(message)
    logging.getLogger("app.config").warning("%s 当前为开发模式，继续启动。", message)

