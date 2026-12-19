"""Cấu hình của Lambda Validate, đọc từ biến môi trường (Terraform của TV5 sẽ set)."""
import os
from dataclasses import dataclass

DEFAULT_MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB = giới hạn JPEG/PNG của Textract
DEFAULT_UPLOAD_PREFIX = "uploads/"
DEFAULT_QUEUE_DELAY_SECONDS = 2


@dataclass(frozen=True)
class Settings:
    documents_table: str
    queue_url: str
    max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES
    upload_prefix: str = DEFAULT_UPLOAD_PREFIX
    upload_bucket: str | None = None
    queue_delay_seconds: int = DEFAULT_QUEUE_DELAY_SECONDS

    def __post_init__(self):
        if not self.documents_table or not self.queue_url:
            raise ValueError("DOCUMENTS_TABLE/QUEUE_URL must not be empty")
        if self.max_file_size_bytes <= 0:
            raise ValueError("MAX_FILE_SIZE_BYTES must be positive")
        if not self.upload_prefix or not self.upload_prefix.endswith("/"):
            raise ValueError("UPLOAD_PREFIX must end with /")
        if type(self.queue_delay_seconds) is not int or not 0 <= self.queue_delay_seconds <= 900:
            raise ValueError("QUEUE_DELAY_SECONDS must be an integer between 0 and 900")


def load_settings(env=None) -> Settings:
    env = os.environ if env is None else env
    return Settings(
        documents_table=env["DOCUMENTS_TABLE"],
        queue_url=env["QUEUE_URL"],
        max_file_size_bytes=int(env.get("MAX_FILE_SIZE_BYTES", DEFAULT_MAX_FILE_SIZE_BYTES)),
        upload_prefix=env.get("UPLOAD_PREFIX", DEFAULT_UPLOAD_PREFIX),
        upload_bucket=env.get("UPLOAD_BUCKET"),
        queue_delay_seconds=int(env.get("QUEUE_DELAY_SECONDS", DEFAULT_QUEUE_DELAY_SECONDS)),
    )
