# Using this repo with Codex or Claude Code

Open the checkout as your project. Codex looks in `.agents/skills/` and Claude Code looks in `.claude/skills/`. Both paths point to the same [skill file](../.agents/skills/regulations-public-comments/SKILL.md). If your checkout doesn't support symlinks, replace the Claude Code link with a directory containing a copy of the canonical `SKILL.md`.

Install the Python library and CLI from PyPI in the environment your agent will use. [Installation guide](installation.md)

```sh
python -m pip install regulations-public-comments
```

In Codex, mention `$regulations-public-comments`. In Claude Code, use `/regulations-public-comments`. You can also describe the job in your own words. For example:

- “Download the comments for document FDA-2009-N-0501-0012 to SQLite and show me where the text is.”
- “Count EPA comments posted January 1–7, 2021. Give me the filters you used.”
- “Resume this docket download into the same SQLite database and tell me how many rows were reused.”

Set `REGULATIONS_GOV_API_KEY` in the environment that starts your agent if you want it to make live requests. The [examples](examples.md) show the same workflows if you'd like to run them yourself.
