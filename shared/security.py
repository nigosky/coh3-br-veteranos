"""Primitivas centrais de segurança unificadas (Radar + Tracker + Ranking + Scheduler).

Fornece: TLS 1.2+, HTTPS-only, bloqueio de redirecionamentos (anti-SSRF), leitura HTTP/Gzip
limitada em streaming (anti-Gzip-Bomb / CWE-409), redaction de segredos em logs e tracebacks,
proteção contra CSV Formula Injection (CWE-1236), anti-symlink (O_NOFOLLOW) e escrita atômica.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import secrets
import ssl
import stat
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

BRT_TZ = timezone(timedelta(hours=-3))
MAX_STEAM_XML_BYTES = 65_536  # 64 KB
SAFE_WEBHOOK_PLACEHOLDER = "DEFINA_NOS_SECRETS_DO_GITHUB_DISCORD_WEBHOOK_URL"
SECRET_FILE_NAME = ".env.secret"

ALLOWED_DISCORD_HOSTS: frozenset[str] = frozenset(
    {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
)

WEBHOOK_PATH_RE = re.compile(r"^/api/(?:v\d+/)?webhooks/\d{15,25}/[A-Za-z0-9_-]{20,120}$")
WEBHOOK_REQUEST_PATH_RE = re.compile(
    r"^/api/(?:v\d+/)?webhooks/\d{15,25}/[A-Za-z0-9_-]{20,120}(?:/messages/\d{15,25})?$"
)

WEBHOOK_REDACT_RE = re.compile(
    r"https?://[^\s/\"'<>]+/api/(?:v\d+/)?webhooks/[^\s\"'<>]+",
    re.IGNORECASE,
)
ENV_SECRET_REDACT_RE = re.compile(
    r"(DISCORD_(?:LOBBY_|RANKING_|DAILY_RECAP_|BATTLEGROUPS_|TRACKER_)?WEBHOOK_URL\s*=\s*)[^\s\"'<>]+",
    re.IGNORECASE,
)
TOKEN_ENV_REDACT_RE = re.compile(
    r"((?:TRACKER_DISPATCH_TOKEN|RANKING_DISPATCH_TOKEN|GITHUB_TOKEN|GH_TOKEN)\s*=\s*)[^\s\"'<>]+",
    re.IGNORECASE,
)
STEAM_API_KEY_QUERY_REDACT_RE = re.compile(
    r"((?:[?&]|%3[fF]|%26)key(?:=|%3[dD]))[^&\s\"'<>]+",
    re.IGNORECASE,
)
STEAM_API_KEY_ENV_REDACT_RE = re.compile(
    r"(STEAM_(?:WEB_)?API_KEY\s*=\s*)[^\s\"'<>]+",
    re.IGNORECASE,
)
STEAM_API_KEY_HEADER_REDACT_RE = re.compile(
    r"(x-webapi-key\s*[:=]\s*)[^\s\"'<>]+",
    re.IGNORECASE,
)
GITHUB_TOKEN_REDACT_RE = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b",
)
AUTH_HEADER_REDACT_RE = re.compile(
    r"(Authorization\s*:\s*(?:Bearer|Basic|Token)\s+)[^\s\"'<>]+",
    re.IGNORECASE,
)
PRIVATE_KEY_REDACT_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")

# Remove caracteres de controle ASCII, zero-width e overrides bidirecionais Unicode (anti-spoofing visual RLO)
UNSAFE_TEXT_CHARS_RE = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]+")
URL_FORBIDDEN_CHARS_RE = re.compile(r"[\x00-\x20\x7f\\]")
URL_PATH_TRAVERSAL_RE = re.compile(r"(?:^|/)\.\.(?:/|$)|%2e%2e|%5c|\\", re.IGNORECASE)

CSV_DANGEROUS_INITIALS = ("=", "+", "-", "@", "|")
_HTTP_THREAD_LOCAL = threading.local()
_EXC_FORMATTER = logging.Formatter()


class RateLimiter:
    """Limitador de taxa thread-safe simples (intervalo mínimo entre requisições HTTP)."""

    def __init__(self, min_interval_sec: float = 0.06, floor_sec: float = 0.01) -> None:
        self.min_interval_sec = max(float(floor_sec), float(min_interval_sec))
        self._next_req_ts = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now_m = time.monotonic()
            target = max(now_m, self._next_req_ts)
            self._next_req_ts = target + self.min_interval_sec
            delay = target - now_m
        if delay > 0:
            time.sleep(delay)


def redact_secrets(text: Any) -> str:
    """Remove qualquer URL/token de Webhook do Discord, chave Steam Web API, token GitHub ou Authorization."""
    raw = str(text or "")
    if not raw:
        return ""
    scrubbed = WEBHOOK_REDACT_RE.sub("[WEBHOOK_REDACTED]", raw)
    scrubbed = ENV_SECRET_REDACT_RE.sub(r"\1[WEBHOOK_REDACTED]", scrubbed)
    scrubbed = TOKEN_ENV_REDACT_RE.sub(r"\1[TOKEN_REDACTED]", scrubbed)
    scrubbed = STEAM_API_KEY_QUERY_REDACT_RE.sub(r"\1[STEAM_KEY_REDACTED]", scrubbed)
    scrubbed = STEAM_API_KEY_ENV_REDACT_RE.sub(r"\1[STEAM_KEY_REDACTED]", scrubbed)
    scrubbed = STEAM_API_KEY_HEADER_REDACT_RE.sub(r"\1[STEAM_KEY_REDACTED]", scrubbed)
    scrubbed = GITHUB_TOKEN_REDACT_RE.sub("[GH_TOKEN_REDACTED]", scrubbed)
    scrubbed = PRIVATE_KEY_REDACT_RE.sub("[PRIVATE_KEY_REDACTED]", scrubbed)
    return AUTH_HEADER_REDACT_RE.sub(r"\1[AUTH_REDACTED]", scrubbed)


REAL_WEBHOOK_LEAK_RE = re.compile(
    r"https?://[^\s/\"'<>]+/api/(?:v\d+/)?webhooks/[0-9]{10,}/[^\s\"'<>]+",
    re.IGNORECASE,
)


def contains_secret_pattern(text: str) -> bool:
    """Retorna True se o texto contiver qualquer padrão real de credencial, webhook numérico ou chave privada."""
    if not text:
        return False
    return bool(
        REAL_WEBHOOK_LEAK_RE.search(text)
        or GITHUB_TOKEN_REDACT_RE.search(text)
        or PRIVATE_KEY_REDACT_RE.search(text)
        or AUTH_HEADER_REDACT_RE.search(text)
        or STEAM_API_KEY_HEADER_REDACT_RE.search(text)
    )


class SecretRedactingFilter(logging.Filter):
    """Filtro global de logging que impede vazamento acidental de Webhooks/tokens em mensagens e tracebacks."""

    @staticmethod
    def _redact_arg(val: Any) -> Any:
        if val is None or isinstance(val, (int, float, bool)):
            return val
        if isinstance(val, (str, BaseException)):
            return redact_secrets(val)
        raw = str(val)
        scrubbed = redact_secrets(raw)
        return scrubbed if scrubbed != raw else val

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {k: self._redact_arg(v) for k, v in record.args.items()}
            elif isinstance(record.args, tuple):
                record.args = tuple(self._redact_arg(a) for a in record.args)
        if record.exc_info:
            try:
                formatted_exc = "".join(traceback.format_exception(*record.exc_info)).rstrip()
            except Exception:
                formatted_exc = _EXC_FORMATTER.formatException(record.exc_info)
            record.exc_text = redact_secrets(formatted_exc)
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact_secrets(record.exc_text)
        return True


def configure_secure_logging(level: int = logging.INFO, datefmt: str = "%Y-%m-%d %H:%M:%S") -> None:
    """Configura o logger raiz e anexa idempotentemente o filtro anti-vazamento em todos os handlers."""
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s [%(levelname)s] %(message)s",
            datefmt=datefmt,
        )
    redact_filter = SecretRedactingFilter()
    if not any(isinstance(f, SecretRedactingFilter) for f in root.filters):
        root.addFilter(redact_filter)
    for handler in root.handlers:
        if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
            handler.addFilter(redact_filter)


def strip_unsafe_chars(raw: Any) -> str:
    """Substitui caracteres de controle e caracteres Unicode invisíveis/BiDi por espaço simples."""
    return UNSAFE_TEXT_CHARS_RE.sub(" ", str(raw or "")).strip()


def sanitize_csv_cell(val: Any) -> Any:
    """Previne CSV Formula Injection (CWE-1236) mesmo com espaços/quebras de linha à esquerda."""
    if not isinstance(val, str):
        return val
    cleaned = UNSAFE_TEXT_CHARS_RE.sub(" ", val.replace("\x00", ""))
    probe = cleaned.lstrip(" ")
    if cleaned.startswith(("\t", "\r", "\n")) or probe.startswith(CSV_DANGEROUS_INITIALS):
        return f"'{cleaned}"
    return cleaned


def create_hardened_ssl_context() -> ssl.SSLContext:
    """Cria contexto TLS 1.2+ com verificação obrigatória de certificado e hostname."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    if hasattr(ssl, "OP_NO_COMPRESSION"):
        ctx.options |= ssl.OP_NO_COMPRESSION
    return ctx


class HttpsOnlySchemeHandler(urllib.request.BaseHandler):
    """Bloqueia no nível do OpenerDirector qualquer esquema fora de HTTPS (defesa em profundidade anti-SSRF/LFI)."""

    handler_order = 100

    def default_open(self, req: Any) -> Any:
        scheme = str(getattr(req, "type", "") or "").lower()
        if scheme != "https":
            raise urllib.error.URLError(f"Esquema '{scheme or '<vazio>'}' bloqueado pela política HTTPS-only.")
        return None

    http_open = default_open
    ftp_open = default_open
    file_open = default_open
    data_open = default_open


class StrictNoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Bloqueia qualquer redirecionamento HTTP 3xx (proteção estrita contra SSRF e vazamento de headers)."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirecionamento HTTP bloqueado por política de segurança",
            headers,
            fp,
        )


def build_no_redirect_https_opener() -> urllib.request.OpenerDirector:
    """Constrói OpenerDirector HTTPS-only seguro sem redirecionamentos, preservando suporte a proxy do ambiente."""
    return urllib.request.build_opener(
        HttpsOnlySchemeHandler(),
        urllib.request.HTTPSHandler(context=create_hardened_ssl_context()),
        StrictNoRedirectHandler(),
    )


def get_thread_no_redirect_https_opener() -> urllib.request.OpenerDirector:
    """Retorna OpenerDirector HTTPS seguro (sem redirecionamentos) reutilizado por thread."""
    opener: urllib.request.OpenerDirector | None = getattr(_HTTP_THREAD_LOCAL, "opener", None)
    if opener is None:
        opener = build_no_redirect_https_opener()
        _HTTP_THREAD_LOCAL.opener = opener
    return opener


def validate_https_endpoint(
    url: str,
    allowed_hosts: set[str] | frozenset[str],
    path_prefix: str = "/",
    path_regex: re.Pattern[str] | None = None,
    allow_query: bool = True,
) -> urllib.parse.ParseResult:
    """Valida esquema HTTPS, host em allowlist, porta 443, ausência de credenciais/fragmentos/traversal e caminho permitido."""
    clean = (url or "").strip()
    if not clean or URL_FORBIDDEN_CHARS_RE.search(clean):
        raise ValueError("URL inválida ou contendo caracteres de controle proibidos.")
    parsed = urllib.parse.urlparse(clean)
    if parsed.scheme != "https":
        raise ValueError("Apenas conexões HTTPS são permitidas.")
    host = (parsed.hostname or "").lower()
    if host not in allowed_hosts:
        raise ValueError(f"Host bloqueado pela allowlist de segurança: {host or '<vazio>'}")
    if parsed.username or parsed.password:
        raise ValueError("Credenciais embutidas na URL são bloqueadas por segurança.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Porta inválida na URL.") from exc
    if port not in (None, 443):
        raise ValueError(f"Porta não autorizada bloqueada: {port}")
    if parsed.params or parsed.fragment or "#" in clean:
        raise ValueError("Parâmetros de caminho ou fragmentos (#...) em URLs de API são bloqueados por segurança.")
    raw_path = parsed.path or ""
    if URL_PATH_TRAVERSAL_RE.search(raw_path) or ".." in raw_path.split("/") or "\\" in raw_path:
        raise ValueError("Path traversal detectado e bloqueado na URL.")
    decoded = raw_path
    for _ in range(3):
        next_decoded = urllib.parse.unquote(decoded)
        if ".." in next_decoded.split("/") or "\\" in next_decoded or "\x00" in next_decoded:
            raise ValueError("Path traversal detectado e bloqueado na URL.")
        if next_decoded == decoded:
            break
        decoded = next_decoded
    if path_prefix and not raw_path.startswith(path_prefix):
        raise ValueError("Caminho da URL fora do escopo permitido.")
    if path_regex is not None and not path_regex.fullmatch(raw_path):
        raise ValueError("Formato do caminho da URL rejeitado pela validação estrita.")
    if not allow_query and (parsed.query or "?" in clean):
        raise ValueError("Query string não permitida nesta URL.")
    return parsed


def validate_discord_webhook_url(url: str, allow_message_subpath: bool = False) -> bool:
    """Valida estritamente URLs de Webhook do Discord (HTTPS, host oficial, porta 443, token válido e somente `?wait=true`)."""
    raw = (url or "").strip().rstrip("/")
    if not raw:
        return False
    pattern = WEBHOOK_REQUEST_PATH_RE if allow_message_subpath else WEBHOOK_PATH_RE
    try:
        parsed = validate_https_endpoint(
            raw,
            ALLOWED_DISCORD_HOSTS,
            path_prefix="/api/",
            path_regex=pattern,
            allow_query=allow_message_subpath,
        )
        if parsed.query:
            q_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            if not q_pairs or any(k != "wait" or v != "true" for k, v in q_pairs):
                return False
        return True
    except ValueError:
        return False


def read_bounded_http_body(resp: Any, max_bytes: int) -> bytes:
    """Lê resposta HTTP em blocos de 64 KB com limite rígido no fio e na descompressão Gzip (anti-Gzip-Bomb / CWE-409)."""
    limit = max(1, int(max_bytes))
    raw_chunks: list[bytes] = []
    wire_total = 0
    while True:
        chunk = resp.read(min(65_536, limit - wire_total + 1))
        if not chunk:
            break
        wire_total += len(chunk)
        if wire_total > limit:
            raise RuntimeError(f"Resposta HTTP excedeu o limite máximo seguro ({limit} bytes).")
        raw_chunks.append(chunk)
    raw = b"".join(raw_chunks)

    encoding = ""
    if hasattr(resp, "headers") and resp.headers is not None:
        encoding = str(resp.headers.get("Content-Encoding", "")).strip().lower()

    if encoding in ("gzip", "x-gzip") and raw:
        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out_chunks: list[bytes] = []
        uz_total = 0
        try:
            for off in range(0, len(raw), 65_536):
                pending = raw[off : off + 65_536]
                while pending:
                    remaining = limit - uz_total
                    piece = decomp.decompress(pending, remaining + 1)
                    uz_total += len(piece)
                    if uz_total > limit or decomp.unconsumed_tail:
                        raise RuntimeError(f"Payload Gzip descomprimido excedeu o limite seguro ({limit} bytes).")
                    if piece:
                        out_chunks.append(piece)
                    pending = decomp.unconsumed_tail
            tail = decomp.flush(limit - uz_total + 1)
            uz_total += len(tail)
            if uz_total > limit:
                raise RuntimeError(f"Payload Gzip descomprimido excedeu o limite seguro ({limit} bytes).")
            if tail:
                out_chunks.append(tail)
            if not decomp.eof:
                raise RuntimeError("Payload Gzip truncado ou corrompido rejeitado.")
        except zlib.error as exc:
            raise RuntimeError("Payload Gzip inválido ou corrompido.") from exc
        return b"".join(out_chunks)

    return raw


def read_bounded_json_file(path: Path, max_bytes: int = 8 * 1024 * 1024) -> Any:
    """Lê e faz parse de JSON local com proteção anti-symlink (O_NOFOLLOW) e limite rígido de tamanho."""
    limit = max(1, int(max_bytes))
    if path.is_symlink():
        raise ValueError(f"Leitura JSON bloqueada em symlink não confiável: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        if exc.errno == errno.ENOENT:
            raise FileNotFoundError(f"Arquivo JSON não encontrado: {path}") from exc
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            raise ValueError(f"Leitura JSON bloqueada em symlink não confiável: {path}") from exc
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Arquivo JSON deve ser um arquivo regular: {path}")
        if st.st_size > limit:
            raise ValueError(f"Arquivo JSON excedeu o limite máximo seguro ({limit} bytes): {path}")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            raw = fh.read(limit + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > limit:
        raise ValueError(f"Arquivo JSON excedeu o limite máximo seguro ({limit} bytes): {path}")
    return json.loads(raw.decode("utf-8"))


def read_local_secret_webhook(base_dir: Path, key_name: str = "DISCORD_WEBHOOK_URL") -> str:
    """Lê chave de Webhook de .env.secret local sem seguir symlinks (O_NOFOLLOW) e reforça chmod 0600."""
    secret_path = base_dir / SECRET_FILE_NAME
    if not secret_path.is_file() or secret_path.is_symlink():
        return ""
    prefix = f"{key_name.strip()}="
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(secret_path, flags)
    except OSError:
        return ""
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return ""
        if os.name == "posix" and (st.st_mode & (stat.S_IRWXG | stat.S_IRWXO)):
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "r", encoding="utf-8") as secret_fp:
            fd = -1
            for line in secret_fp.read().splitlines():
                stripped = line.strip()
                if stripped.startswith(prefix):
                    return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        return ""
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
    return ""


def write_local_secret_webhook(base_dir: Path, webhook_url: str, key_name: str = "DISCORD_WEBHOOK_URL") -> Path:
    """Grava Webhook em .env.secret com permissão restrita 0600 (somente dono) e O_NOFOLLOW."""
    secret_path = base_dir / SECRET_FILE_NAME
    if secret_path.is_symlink():
        raise RuntimeError(f"Recusando gravar segredo em symlink: {secret_path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(secret_path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as secret_fp:
        secret_fp.write(f"{key_name.strip()}={webhook_url.strip()}\n")
    if os.name == "posix":
        try:
            os.chmod(secret_path, 0o600)
        except OSError:
            pass
    return secret_path


def resolve_safe_db_path(base_dir: Path, cfg_db_path: str | None) -> Path:
    """Resolve caminho SQLite bloqueando Path Traversal e symlinks fora do diretório do projeto."""
    env_db = os.environ.get("SQLITE_DB_PATH", "").strip()
    if env_db:
        env_candidate = Path(env_db)
        if env_candidate.is_symlink():
            raise RuntimeError(f"Caminho SQLITE_DB_PATH não pode ser symlink: {env_candidate}")
        return env_candidate.resolve()

    base_resolved = base_dir.resolve()
    raw = str(cfg_db_path or "./coh3_br_matches.db").strip() or "./coh3_br_matches.db"
    candidate = Path(raw)
    raw_target = candidate if candidate.is_absolute() else (base_resolved / candidate)
    if raw_target.is_symlink():
        raise RuntimeError(f"Caminho do banco SQLite não pode ser symlink: {raw_target}")
    resolved = raw_target.resolve()
    try:
        resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise ValueError(f"Caminho de banco SQLite fora do diretório seguro bloqueado: {raw}") from exc
    return resolved


def resolve_data_dir(base_dir: Path) -> Path:
    """Retorna diretório de exportação de dados (permite COH3_DATA_DIR em containers read-only)."""
    env_dir = os.environ.get("COH3_DATA_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).resolve()
        p.mkdir(parents=True, exist_ok=True)
        return p
    return base_dir.resolve()


def atomic_write_bytes(target_path: Path, content: bytes) -> None:
    """Escreve arquivo binário atomicamente via arquivo temporário imprevisível com O_NOFOLLOW, bloqueando symlinks."""
    if target_path.is_symlink():
        raise RuntimeError(f"Escrita bloqueada em symlink não confiável: {target_path}")
    tmp_path = target_path.with_name(f".{target_path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp_path, flags, 0o644)
        with os.fdopen(fd, "wb") as tmp_fp:
            tmp_fp.write(content)
        if target_path.is_symlink():
            raise RuntimeError(f"Escrita bloqueada em symlink não confiável: {target_path}")
        os.replace(tmp_path, target_path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def atomic_write_text(target_path: Path, content: str) -> None:
    """Escreve arquivo de texto UTF-8 atomicamente via arquivo temporário imprevisível, bloqueando symlinks."""
    atomic_write_bytes(target_path, content.encode("utf-8"))


def resolve_discord_webhook(cfg: dict[str, Any], dedicated_env_var: str | None = None) -> str:
    """Resolve URL de Webhook Discord validada: prioriza env dedicada (se informada) com fallback para config."""
    if dedicated_env_var:
        dedicated = os.environ.get(dedicated_env_var, "").strip()
        if dedicated and validate_discord_webhook_url(dedicated):
            return dedicated
    fallback = str(cfg.get("discord_webhook_url") or "").strip()
    return fallback if validate_discord_webhook_url(fallback) else ""


def write_preview_attachments(preview_dir: Path, attachments: list[tuple[str, bytes, Any]]) -> Path:
    """Valida diretório de prévia (bloqueando symlinks e traversal) e salva anexos PNG atomicamente."""
    if preview_dir.is_symlink():
        raise RuntimeError(f"Diretório de prévia não pode ser symlink: {preview_dir}")
    preview_dir.mkdir(parents=True, exist_ok=True)
    preview_root = preview_dir.resolve()
    for fname, png_bytes, _ in attachments:
        safe_name = Path(fname).name
        out_file = preview_root / safe_name
        if out_file.is_symlink() or out_file.resolve().parent != preview_root:
            raise RuntimeError(f"Destino de prévia bloqueado por segurança: {fname}")
        atomic_write_bytes(out_file, png_bytes)
    return preview_root
