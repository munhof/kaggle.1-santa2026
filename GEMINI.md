# Gemini CLI — Santa 2026 Research Workspace

@AGENTS.md

## Configuración específica de Gemini CLI

- Los subagentes especializados de investigación residen en `.gemini/agents/*.md` (`arithmetic`, `dag_lns`, `multistart`, `recombination`, `synthesis`, `validator`).
- La configuración original de Codex en `.codex/` se conserva intacta como referencia.
- Todos los agentes deben registrar hashes SHA-256, presupuestos de CPU, comandos reproducibles y validar cualquier mejora física con `validate_submission.py`.
