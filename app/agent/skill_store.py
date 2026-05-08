"""Local skill persistence for self-discovered reusable operations."""
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List


def get_skills_root() -> Path:
    """Return the local skill root for this product, with env override support."""
    configured = os.getenv("SELF_MEDIA_AGENT_SKILLS_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".self_media_agent" / "skills"


@dataclass
class SkillWriteResult:
    """Result of writing a local reusable skill."""

    skill_key: str
    skill_dir: Path
    skill_md: Path
    script_path: Path

    def model_dump(self) -> Dict[str, str]:
        """Return a JSON-serializable representation."""
        return {
            "skill_key": self.skill_key,
            "skill_dir": str(self.skill_dir),
            "skill_md": str(self.skill_md),
            "script_path": str(self.script_path),
        }


class LocalSkillStore:
    """Persist generated skills under ~/.self_media_agent/skills safely."""

    def write_python_skill(
        self,
        skill_key: str,
        title: str,
        description: str,
        python_code: str,
        usage_notes: str = "",
        source_summary: str = "",
    ) -> SkillWriteResult:
        """Create or update a local Python skill package."""
        safe_key = self._safe_skill_key(skill_key)
        code = str(python_code or "").strip()
        if not code:
            raise ValueError("python_code 不能为空")

        root = get_skills_root().resolve()
        skill_dir = (root / safe_key).resolve()
        if root not in skill_dir.parents and skill_dir != root:
            raise ValueError("skill_key 解析到了非法目录")

        skill_dir.mkdir(parents=True, exist_ok=True)
        script_path = skill_dir / "skill.py"
        skill_md = skill_dir / "SKILL.md"
        script_path.write_text(code + "\n", encoding="utf-8")
        skill_md.write_text(
            self._build_skill_markdown(
                skill_key=safe_key,
                title=title,
                description=description,
                usage_notes=usage_notes,
                source_summary=source_summary,
                script_name=script_path.name,
            ),
            encoding="utf-8",
        )
        return SkillWriteResult(
            skill_key=safe_key,
            skill_dir=skill_dir,
            skill_md=skill_md,
            script_path=script_path,
        )

    def load_skill_markdown(self, limit: int = 5, max_chars_per_skill: int = 2400) -> List[str]:
        """Load local SKILL.md files as read-only context for the Agent."""
        root = get_skills_root().expanduser()
        if not root.exists():
            return []

        snippets: List[str] = []
        for skill_md in sorted(root.glob("*/SKILL.md"))[: max(0, limit)]:
            try:
                content = skill_md.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if not content:
                continue
            snippets.append(f"[local:{skill_md.parent.name}] {content[:max_chars_per_skill]}")
        return snippets

    def _safe_skill_key(self, value: str) -> str:
        key = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(value or "").strip().lower()).strip("-")
        if not key:
            raise ValueError("skill_key 不能为空")
        return key[:80]

    def _build_skill_markdown(
        self,
        skill_key: str,
        title: str,
        description: str,
        usage_notes: str,
        source_summary: str,
        script_name: str,
    ) -> str:
        created_at = datetime.utcnow().isoformat()
        return (
            f"# {title or skill_key}\n\n"
            f"- key: `{skill_key}`\n"
            f"- created_at: `{created_at}`\n"
            f"- runtime: `python`\n"
            f"- entrypoint: `{script_name}`\n\n"
            "## Description\n\n"
            f"{description or '由 Agent 沙箱试错固化的可复用技能。'}\n\n"
            "## Usage Notes\n\n"
            f"{usage_notes or '后续任务可按需加载此脚本作为程序化记忆。'}\n\n"
            "## Source Summary\n\n"
            f"{source_summary or '暂无来源摘要。'}\n"
        )


local_skill_store = LocalSkillStore()
