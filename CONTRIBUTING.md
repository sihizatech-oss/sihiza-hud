# Contributing to Sihiza HUD / Contribuir a Sihiza HUD

Thank you for helping improve **Sihiza HUD**! All contributions—bug fixes, new Zabbix-compatible templates, translations, and performance improvements—are welcome.

¡Gracias por ayudar a mejorar **Sihiza HUD**! Todo aporte —correcciones, nuevos templates Zabbix, traducciones y mejoras de rendimiento— es bienvenido.

## Workflow / Flujo de trabajo

1. **Fork** the repository and create a branch from `main`:
   ```bash
   git checkout -b fix/short-description
   # or: git checkout -b feat/template-or-feature
   ```
2. **Test locally** before opening a Pull Request:
   ```bash
   python3 -m py_compile src/sihiza_hud/*.py
   PYTHONPATH=src python3 -m unittest discover -s tests -v
   ```
3. **Optional `.deb` package check** (Debian/Ubuntu):
   ```bash
   ./scripts/build-deb.sh
   ```
4. **Open a Pull Request** targeting `main` using the PR template.

## Guidelines / Reglas básicas

- Keep dependencies minimal: prefer Linux `/proc` and `/sys` kernel probes and Python stdlib + GTK 3 (`PyGObject`).
- Never include personal IPs, credentials, tokens, `.env`, or local `~/.config/sihiza-hud/*.json` files.
- Add or update unit tests in `tests/` for bug fixes or new alert/template logic.
- Keep UI labels concise and consider both English (`en.json`) and Spanish (`es.json`).
