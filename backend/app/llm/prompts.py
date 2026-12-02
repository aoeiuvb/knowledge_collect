"""提示词模板库：内置模板 + 运行时覆盖。模板使用 {{var}} 占位。"""

from __future__ import annotations

from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"

TEMPLATE_META: dict[str, str] = {
    "summarize": "单篇总结",
    "summarize_chunk": "长文分段总结",
    "summarize_merge": "分段总结合并",
    "classify": "自动归类",
    "research_agent": "采集智能体（主流程）",
    "synthesize": "多来源综合总结",
    "optimize_prompt": "提示词优化",
}


class PromptLibrary:
    def __init__(self, overrides: dict[str, str] | None = None) -> None:
        self.overrides = {k: v for k, v in (overrides or {}).items() if v and v.strip()}

    @staticmethod
    def builtin(name: str) -> str:
        return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")

    def raw(self, name: str) -> str:
        return self.overrides.get(name) or self.builtin(name)

    def render(self, name: str, **variables: object) -> str:
        text = self.raw(name)
        for key, value in variables.items():
            text = text.replace("{{" + key + "}}", str(value if value is not None else ""))
        return text

    def listing(self) -> list[dict[str, object]]:
        return [
            {
                "name": name,
                "label": label,
                "content": self.raw(name),
                "builtin": self.builtin(name),
                "overridden": name in self.overrides,
            }
            for name, label in TEMPLATE_META.items()
        ]
