"""内容提取：HTML → 完整 Markdown + 元数据，图片本地化，内容哈希。"""

from app.extractor.html_to_markdown import Extracted, extract

__all__ = ["Extracted", "extract"]
