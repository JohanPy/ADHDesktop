## Summary
Describe the change clearly and concisely.

## Checklist
- [ ] Tests pass locally (`pytest -v`)
- [ ] If user-facing strings changed, ran `scripts/compile_locales.py --extract` and updated `en`, `fr`, `it`, `es`, `de` catalogs (`scripts/compile_locales.py --check`)
- [ ] No personal credentials, URLs, or local paths included
- [ ] Works cleanly on headless CI (no mandatory GTK imports in pure engines)
