"""E2B sandbox adapter for generated Python code."""
import asyncio
import os
from dataclasses import dataclass, field
from typing import Any, Dict


DEFAULT_SANDBOX_TIMEOUT_SECONDS = 120


@dataclass
class SandboxRunResult:
    """Normalized result from a sandbox execution."""

    ok: bool
    stdout: str = ""
    stderr: str = ""
    error: str = ""
    artifacts: Dict[str, Any] = field(default_factory=dict)

    def model_dump(self) -> Dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "ok": self.ok,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "error": self.error,
            "artifacts": self.artifacts,
        }


class E2BSandboxService:
    """Run generated Python code inside an E2B Code Interpreter sandbox."""

    async def run_python(
        self,
        code: str,
        timeout_seconds: int = DEFAULT_SANDBOX_TIMEOUT_SECONDS,
    ) -> SandboxRunResult:
        """Execute Python code in E2B and return stdout/stderr for reflection."""
        normalized_code = str(code or "").strip()
        if not normalized_code:
            return SandboxRunResult(ok=False, error="code 不能为空")

        api_key = os.getenv("E2B_API_KEY", "").strip()
        if not api_key:
            return SandboxRunResult(ok=False, error="E2B_API_KEY 未配置，无法启动云沙箱")

        timeout = max(1, min(int(timeout_seconds or DEFAULT_SANDBOX_TIMEOUT_SECONDS), 600))
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._run_python_sync, normalized_code, api_key),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            return SandboxRunResult(ok=False, error=f"E2B 沙箱执行超时：{timeout}s")
        except Exception as exc:
            return SandboxRunResult(ok=False, error=f"E2B 沙箱执行失败：{exc}")

    def _run_python_sync(self, code: str, api_key: str) -> SandboxRunResult:
        """Synchronous E2B execution wrapped by asyncio.to_thread."""
        try:
            from e2b_code_interpreter import Sandbox
        except ImportError as exc:
            return SandboxRunResult(
                ok=False,
                error="缺少 e2b-code-interpreter 依赖，请先安装 requirements.txt",
                stderr=str(exc),
            )

        sandbox = None
        try:
            sandbox = self._create_sandbox(Sandbox, api_key)
            execution = self._run_code(sandbox, code)
            return self._normalize_execution(execution)
        finally:
            self._close_sandbox(sandbox)

    def _create_sandbox(self, sandbox_cls: Any, api_key: str) -> Any:
        """Create a sandbox across supported E2B SDK versions."""
        try:
            return sandbox_cls(api_key=api_key)
        except TypeError:
            os.environ["E2B_API_KEY"] = api_key
            if hasattr(sandbox_cls, "create"):
                return sandbox_cls.create()
            return sandbox_cls()

    def _run_code(self, sandbox: Any, code: str) -> Any:
        """Run code across supported E2B SDK method names."""
        if hasattr(sandbox, "run_code"):
            return sandbox.run_code(code)
        if hasattr(sandbox, "notebook") and hasattr(sandbox.notebook, "exec_cell"):
            return sandbox.notebook.exec_cell(code)
        if hasattr(sandbox, "commands") and hasattr(sandbox.commands, "run"):
            return sandbox.commands.run(f"python - <<'PY'\n{code}\nPY")
        raise RuntimeError("当前 e2b-code-interpreter SDK 未提供可识别的 Python 执行方法")

    def _normalize_execution(self, execution: Any) -> SandboxRunResult:
        """Normalize SDK-specific execution objects into SandboxRunResult."""
        stdout = self._text_attr(execution, "stdout") or self._logs_text(execution, "stdout")
        stderr = self._text_attr(execution, "stderr") or self._logs_text(execution, "stderr")
        error = self._extract_error(execution)
        artifacts = self._extract_artifacts(execution)
        return SandboxRunResult(
            ok=not bool(error or stderr),
            stdout=stdout,
            stderr=stderr,
            error=error,
            artifacts=artifacts,
        )

    def _text_attr(self, value: Any, attr_name: str) -> str:
        attr = getattr(value, attr_name, "")
        if attr is None:
            return ""
        if isinstance(attr, list):
            return "\n".join(str(item) for item in attr)
        return str(attr)

    def _logs_text(self, value: Any, stream_name: str) -> str:
        logs = getattr(value, "logs", None)
        if logs is None:
            return ""
        stream = getattr(logs, stream_name, "")
        if isinstance(stream, list):
            return "\n".join(str(item) for item in stream)
        return str(stream or "")

    def _extract_error(self, value: Any) -> str:
        error = getattr(value, "error", None)
        if not error:
            return ""
        if isinstance(error, str):
            return error
        return str(getattr(error, "value", "") or getattr(error, "name", "") or error)

    def _extract_artifacts(self, value: Any) -> Dict[str, Any]:
        results = getattr(value, "results", None)
        if not results:
            return {}
        return {"results": self._jsonable(results)}

    def _jsonable(self, value: Any) -> Any:
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, dict):
            return {str(key): self._jsonable(item) for key, item in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [self._jsonable(item) for item in value]
        if hasattr(value, "model_dump"):
            return self._jsonable(value.model_dump())
        if hasattr(value, "dict"):
            return self._jsonable(value.dict())
        return str(value)

    def _close_sandbox(self, sandbox: Any) -> None:
        if sandbox is None:
            return
        close = getattr(sandbox, "kill", None) or getattr(sandbox, "close", None)
        if callable(close):
            close()


e2b_sandbox_service = E2BSandboxService()
