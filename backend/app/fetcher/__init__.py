"""抓取层：对外只暴露 Fetcher 协议与 FetchResult。"""

from app.fetcher.base import FetchError, FetchResult, Fetcher

__all__ = ["FetchError", "FetchResult", "Fetcher"]
