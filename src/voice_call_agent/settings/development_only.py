"""Settings meant for a developer's machine only, refused in production with their reason."""

from collections.abc import Mapping

from voice_call_agent.settings.settings_errors import UnsafeSettingsError

_WHY_DEVELOPMENT_ONLY = {
    "BROWSER_PRACTICE_ENABLED": "the entry has no authentication",
    "SCHEDULING_BACKEND=practice": "its businesses are fictitious",
    "CONVERSATION_TRANSCRIPTS_DIR": "transcripts keep what callers say",
    "LOG_FILE_PATH": "Pipecat logs conversation content at DEBUG",
}


def refuse_development_only(in_use: Mapping[str, bool]) -> None:
    """Raises for the first development-only setting in use: call it only in production."""
    for setting, used in in_use.items():
        if used:
            raise UnsafeSettingsError(
                f"{setting} needs ENVIRONMENT=development: {_WHY_DEVELOPMENT_ONLY[setting]}"
            )
