import json
import os

LOCALES_DIR = os.path.join(os.path.dirname(__file__), "locales")


class Translator:
    def __init__(self, lang: str = "es"):
        self._cache = {}
        self.lang = "es"
        self.set_lang(lang)

    def available_languages(self):
        return [("es", "Español"), ("en", "English")]

    def set_lang(self, lang: str):
        if lang not in ("es", "en"):
            lang = "es"
        self.lang = lang
        if lang not in self._cache:
            path = os.path.join(LOCALES_DIR, f"{lang}.json")
            with open(path, encoding="utf-8") as f:
                self._cache[lang] = json.load(f)

    def t(self, key: str, default: str | None = None) -> str:
        return self._cache.get(self.lang, {}).get(key, default if default is not None else key)
