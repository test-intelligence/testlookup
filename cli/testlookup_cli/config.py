"""CLI configuration — profiles, config dir, and environment resolution."""
import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from platformdirs import user_config_dir

from testlookup_cli.errors import EXIT_VALIDATION, CLIError

APP_NAME = "testlookup"
#: The server a CLI nobody configured talks to. Local development relies on it.
DEFAULT_URL = "http://localhost:8000"
#: The profile name used when none is selected. It need not be saved.
DEFAULT_PROFILE = "default"
#: ``source`` of a profile that is not saved: built from the environment
#: variables, or (neither is set) from the default URL alone.
SOURCE_ENV = "env"
SOURCE_DEFAULT = "default"
CONFIG_DIR = Path(user_config_dir(APP_NAME))
PROFILES_FILE = CONFIG_DIR / "profiles.json"
ACTIVE_FILE = CONFIG_DIR / "active_profile"

# profiles.json holds API keys and refresh tokens (re-audit L5). On POSIX it is
# written owner-only; Windows has no POSIX mode bits (os.chmod only toggles the
# read-only flag), and the per-user %APPDATA% ACL is what protects it there.
_IS_POSIX = os.name == "posix"
_FILE_MODE = 0o600
_DIR_MODE = 0o700


def _ensure_config_dir() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
    if _IS_POSIX:
        # mkdir's mode is filtered by the umask and ignored for a directory
        # that already exists, so set it explicitly.
        os.chmod(CONFIG_DIR, _DIR_MODE)


def _write_private(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically, owner-only on POSIX.

    The temp file comes from ``mkstemp`` (mode 0600 from creation, so the
    secret is never readable by others, not even briefly), is fsynced, then
    renamed over the target: a crash leaves the old file or the new one, never
    a truncated one, and a pre-existing 0644 file is REPLACED by a 0600 one
    rather than rewritten in place with its old mode.
    """
    _ensure_config_dir()
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            if _IS_POSIX:
                os.chmod(tmp, _FILE_MODE)
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def _load_profiles() -> dict:
    if PROFILES_FILE.exists():
        return json.loads(PROFILES_FILE.read_text())
    return {}


def _save_profiles(profiles: dict) -> None:
    _write_private(PROFILES_FILE, json.dumps(profiles, indent=2))


def get_active_profile_name() -> str:
    """Get the active profile name (env override > file > 'default')."""
    env = os.environ.get("TESTLOOKUP_PROFILE")
    if env:
        return env
    if ACTIVE_FILE.exists():
        return ACTIVE_FILE.read_text().strip()
    return DEFAULT_PROFILE


def set_active_profile(name: str) -> None:
    _write_private(ACTIVE_FILE, name)


def clear_active_profile() -> None:
    """Forget the active profile, so ``default`` is used (after the active profile was deleted)."""
    try:
        ACTIVE_FILE.unlink()
    except FileNotFoundError:
        pass


#: Profile names already warned about, so one command warns once (D-123).
_env_ignored_warned: set[str] = set()

#: The server address: the CLI's name, then the name the reporters use for the
#: same setting ("also accepted", issue 987). The first that is set wins.
ENV_URL = ("TESTLOOKUP_URL", "TESTLOOKUP_ENDPOINT")
ENV_API_KEY = "TESTLOOKUP_API_KEY"
#: The reporters' credential variable: a bearer token, or (a value that starts
#: with ``qai_``) an API key. Read only when ``TESTLOOKUP_API_KEY`` is not set.
ENV_TOKEN = "TESTLOOKUP_TOKEN"
API_KEY_PREFIX = "qai_"

_ENV_FALLBACK_VARS = (ENV_API_KEY, *ENV_URL, ENV_TOKEN)


def env_url() -> tuple[Optional[str], Optional[str]]:
    """The server address from the environment and the variable it came from; ``(None, None)`` when unset."""
    for var in ENV_URL:
        value = os.environ.get(var)
        if value:
            return value, var
    return None, None


def env_credential() -> tuple[Optional[str], Optional[str], Optional[str]]:
    """``(api key, bearer token, variable)`` from the environment; at most one of the first two is set.

    ``TESTLOOKUP_API_KEY`` wins. ``TESTLOOKUP_TOKEN`` is read as the reporters
    read it: a value with the ``qai_`` prefix is an API key, anything else a
    bearer token.
    """
    api_key = os.environ.get(ENV_API_KEY)
    if api_key:
        return api_key, None, ENV_API_KEY
    token = os.environ.get(ENV_TOKEN)
    if not token:
        return None, None, None
    if token.startswith(API_KEY_PREFIX):
        return token, None, ENV_TOKEN
    return None, token, ENV_TOKEN


def _warn_env_ignored(name: str) -> None:
    """Say on stderr that a saved profile hides ``TESTLOOKUP_API_KEY`` / ``TESTLOOKUP_URL`` (or their other names).

    The precedence is documented (a saved profile wins; the variables are the
    fallback for an unsaved name), but nothing said so at run time: on a reused
    CI runner the job ran as whoever last ran ``auth login`` (D-123). Stderr,
    so ``-o json`` on stdout stays parseable.
    """
    ignored = [var for var in _ENV_FALLBACK_VARS if os.environ.get(var)]
    if not ignored or name in _env_ignored_warned:
        return
    _env_ignored_warned.add(name)
    from testlookup_cli import output  # late: output must not load at config import

    names = " and ".join(ignored) if len(ignored) < 3 else f"{', '.join(ignored[:-1])} and {ignored[-1]}"
    verb = "are" if len(ignored) > 1 else "is"
    output.print_warning(
        f"Using saved profile '{name}'; {names} {verb} set and ignored. "
        "To use the environment, select a profile name that is not saved "
        "(for example TESTLOOKUP_PROFILE=env)."
    )


class UnknownProfileError(CLIError):
    """``--profile NAME`` names a profile that is not saved, and the environment supplies none either."""

    def __init__(self, name: str, known: list[str]):
        listed = f"Known profiles: {', '.join(sorted(known))}." if known else "No profiles are saved."
        super().__init__(
            f"Profile '{name}' does not exist. {listed} "
            f"Run 'testlookup auth login --profile {name} --url <url>' to create it, or set TESTLOOKUP_URL "
            "and TESTLOOKUP_API_KEY to use the environment under that name.",
            EXIT_VALIDATION,
        )


def get_profile(name: Optional[str] = None) -> dict:
    """Load a profile by name. Falls back to env vars if no profile found.

    A profile that is not saved carries ``source``: ``env`` when
    ``TESTLOOKUP_URL`` or ``TESTLOOKUP_API_KEY`` is set, else ``default`` (nothing
    is configured and the URL is ``DEFAULT_URL``). A saved profile has no
    ``source`` key; nothing writes the key to disk.

    The reporters' names are also accepted: ``TESTLOOKUP_ENDPOINT`` for the
    URL and ``TESTLOOKUP_TOKEN`` for the credential (see :func:`env_credential`).
    ``TESTLOOKUP_URL`` and ``TESTLOOKUP_API_KEY`` win when both names are set.
    A credential read from ``TESTLOOKUP_TOKEN`` adds ``credential_var`` to the
    profile, so a refused request can name the variable to fix.

    A name given explicitly (``--profile NAME``) that is neither saved nor
    backed by the environment raises :class:`UnknownProfileError`: it used to
    mean ``http://localhost:8000`` without a word (issue 983). An unsaved name
    WITH the variables set is the documented way to select the environment and
    still works, as does the built-in ``default``.
    """
    explicit = name
    name = name or get_active_profile_name()
    profiles = _load_profiles()

    if name in profiles:
        _warn_env_ignored(name)
        return profiles[name]

    # Fallback to env vars
    url, _url_var = env_url()
    api_key, token, credential_var = env_credential()
    if explicit and explicit != DEFAULT_PROFILE and not (url or api_key or token):
        raise UnknownProfileError(explicit, list(profiles))
    profile = {
        "name": name,
        "url": url or DEFAULT_URL,
        "auth_type": "api_key" if api_key else "jwt",
        "api_key": api_key,
        "source": SOURCE_ENV if (url or api_key or token) else SOURCE_DEFAULT,
    }
    if token:
        profile["access_token"] = token
    if credential_var and credential_var != ENV_API_KEY:
        profile["credential_var"] = credential_var
    return profile


def get_saved_profile(name: Optional[str] = None) -> Optional[dict]:
    """The profile as saved in ``profiles.json``, or ``None`` when it is not saved.

    ``get_profile`` answers for an unsaved name with a profile built from
    ``TESTLOOKUP_URL`` / ``TESTLOOKUP_API_KEY``. A caller that is about to
    write the profile back (``auth logout``) must tell the two apart, or it
    copies an API key that lived only in the environment onto disk.
    """
    name = name or get_active_profile_name()
    return _load_profiles().get(name)


def save_profile(name: str, profile: dict) -> None:
    """Save a profile to disk."""
    profiles = _load_profiles()
    profile["name"] = name
    profiles[name] = profile
    _save_profiles(profiles)


def delete_profile(name: str) -> bool:
    """Delete a profile. Returns True if it existed."""
    profiles = _load_profiles()
    if name in profiles:
        del profiles[name]
        _save_profiles(profiles)
        return True
    return False


def list_profiles() -> list[dict]:
    """List all saved profiles."""
    profiles = _load_profiles()
    active = get_active_profile_name()
    result = []
    for name, p in profiles.items():
        result.append({**p, "name": name, "active": name == active})
    return result
