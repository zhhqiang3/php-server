"""多语言支持：内置最常用的 20 种语言与全应用界面文案翻译。"""

from __future__ import annotations

from dataclasses import dataclass

from core.locales.cjk_eu import CJK_EU
from core.locales.en import EN
from core.locales.world import WORLD
from core.locales.zh_cn import ZH_CN
from core.paths import load_config, save_config

DEFAULT_LANGUAGE = "zh-CN"


@dataclass(frozen=True)
class Language:
    code: str
    native_name: str
    english_name: str

    @property
    def display_label(self) -> str:
        if self.native_name == self.english_name:
            return f"{self.native_name} ({self.code})"
        return f"{self.native_name} — {self.english_name} ({self.code})"


# 全球及开发者最常用的 20 种语言
LANGUAGES: tuple[Language, ...] = (
    Language("zh-CN", "简体中文", "Simplified Chinese"),
    Language("zh-TW", "繁體中文", "Traditional Chinese"),
    Language("en", "English", "English"),
    Language("ja", "日本語", "Japanese"),
    Language("ko", "한국어", "Korean"),
    Language("es", "Español", "Spanish"),
    Language("fr", "Français", "French"),
    Language("de", "Deutsch", "German"),
    Language("pt", "Português", "Portuguese"),
    Language("ru", "Русский", "Russian"),
    Language("it", "Italiano", "Italian"),
    Language("nl", "Nederlands", "Dutch"),
    Language("pl", "Polski", "Polish"),
    Language("tr", "Türkçe", "Turkish"),
    Language("ar", "العربية", "Arabic"),
    Language("vi", "Tiếng Việt", "Vietnamese"),
    Language("th", "ไทย", "Thai"),
    Language("id", "Bahasa Indonesia", "Indonesian"),
    Language("hi", "हिन्दी", "Hindi"),
    Language("uk", "Українська", "Ukrainian"),
)

LANGUAGE_MAP: dict[str, Language] = {lang.code: lang for lang in LANGUAGES}
QUICK_LANGUAGES: tuple[str, ...] = ("zh-CN", "zh-TW", "en", "ja", "ko")

TRANSLATIONS: dict[str, dict[str, str]] = {
    "zh-CN": ZH_CN,
    "en": EN,
    **CJK_EU,
    **WORLD,
}


def current_language() -> str:
    """读取当前配置的界面语言代码；无效或未配置时回退默认简体中文。"""
    code = str(load_config().get("ui", {}).get("language", DEFAULT_LANGUAGE))
    return code if code in LANGUAGE_MAP else DEFAULT_LANGUAGE


def save_language(code: str) -> str:
    """持久化界面语言到 config.yaml。"""
    valid = code if code in LANGUAGE_MAP else DEFAULT_LANGUAGE
    cfg = load_config()
    cfg.setdefault("ui", {})["language"] = valid
    save_config(cfg)
    return valid


def get_language(code: str | None = None) -> Language:
    lang_code = code or current_language()
    return LANGUAGE_MAP.get(lang_code, LANGUAGE_MAP[DEFAULT_LANGUAGE])


def tr(key: str, lang: str | None = None, **kwargs) -> str:
    """按语言代码翻译界面文案：缺失键依次回退 English -> 简体中文 -> key。"""
    code = lang or current_language()
    table = TRANSLATIONS.get(code, {})
    text = (
        table.get(key)
        or TRANSLATIONS["en"].get(key)
        or TRANSLATIONS[DEFAULT_LANGUAGE].get(key)
        or key
    )
    if kwargs:
        return text.format(**kwargs)
    return text
