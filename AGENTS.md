# Repository Rules

- Preserve user changes. Clarify ambiguous requests before acting.
- Commit locally only; never push without explicit user approval.
- Use English in all code, comments, docstrings, tests, scripts, templates, help,
  diagnostics, logs and generated messages. Keep README.md in Chinese.
- Preserve user data, Unicode paths, vendor logs, CLI anchors and JSON contracts.
- Target Python 3.10+. Follow PEP 8 and the Ruff settings in pyproject.toml.
  Keep CLI rendering separate from business logic; type new public APIs.
- Add regression tests for changed behavior. Run the language, style, test and
  packaging checks relevant to each change. Never touch hardware implicitly.
- Update README.md and affected help or skills when behavior changes.
- Bump `hqbuddy/__init__.py` `__version__` for each behavior-changing batch and
  keep the marked README version line synchronized. Never bypass hooks.
- Keep internal plans, evidence, local tools and vendor artifacts out of Git.
  Never reference internal design documents from product code, help, README or skills.
- Enable hooks after cloning with `git config core.hooksPath hooks`.
- Run checks: `py -3 tools/check_language.py`, `py -3 -m ruff check .`,
  `py -3 -m pytest -q tests`.
