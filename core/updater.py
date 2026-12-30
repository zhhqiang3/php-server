"""LanStack 版本更新：检查 GitHub Releases、后台下载与指定目录安装/自更新。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests

from core.downloader import ProgressFn, download
from core.paths import load_config, resolve, save_config
from core.version import APP_VERSION

GITHUB_REPO = "zhhqiang3/php-server"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
DEFAULT_EXE_NAME = "php-server.exe"

_VER_NUM_RE = re.compile(r"\d+")


@dataclass(frozen=True)
class UpdateSettings:
    check_on_startup: bool = True
    auto_download: bool = False
    install_dir: str = ""
    skipped_version: str = ""


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag_name: str
    name: str
    notes: str
    published_at: str
    html_url: str
    asset_name: str = ""
    asset_url: str = ""
    asset_size: int = 0
    sha256: str = ""


@dataclass(frozen=True)
class UpdateCheckResult:
    current_version: str
    has_update: bool
    release: ReleaseInfo | None
    checked_at: str


@dataclass(frozen=True)
class InstallResult:
    mode: str  # "direct" | "self_replace"
    target_dir: Path
    target_exe: Path | None
    needs_restart: bool = False
    relaunched: bool = False
    helper_script: Path | None = None
    copied_config_files: int = 0


def parse_version(version_str: str) -> tuple[tuple[int, ...], int]:
    """把版本号转为可比较的 ((major, minor, patch, ...), stable_flag)。"""
    raw = str(version_str or "").strip().lstrip("vV")
    if not raw:
        return (0,), 1
    main, sep, pre = raw.partition("-")
    parts = [int(n) for n in _VER_NUM_RE.findall(main)]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    if not parts:
        parts = [0]
    stable = 0 if sep and pre else 1
    return tuple(parts), stable


def normalize_version(version_str: str) -> str:
    return str(version_str or "").strip().lstrip("vV")


def is_newer_version(remote: str, local: str = APP_VERSION) -> bool:
    r_nums, r_stable = parse_version(remote)
    l_nums, l_stable = parse_version(local)
    max_len = max(len(r_nums), len(l_nums))
    r_padded = r_nums + (0,) * (max_len - len(r_nums))
    l_padded = l_nums + (0,) * (max_len - len(l_nums))
    if r_padded != l_padded:
        return r_padded > l_padded
    return r_stable > l_stable


def load_update_settings() -> UpdateSettings:
    """从 config.yaml 读取 update 配置。"""
    cfg = load_config()
    raw = cfg.get("update")
    if not isinstance(raw, dict):
        raw = {}
    return UpdateSettings(
        check_on_startup=bool(raw.get("check_on_startup", True)),
        auto_download=bool(raw.get("auto_download", False)),
        install_dir=str(raw.get("install_dir", "") or "").strip(),
        skipped_version=normalize_version(str(raw.get("skipped_version", "") or "")),
    )


def save_update_settings(
    *,
    check_on_startup: bool | None = None,
    auto_download: bool | None = None,
    install_dir: str | Path | None = None,
    skipped_version: str | None = None,
) -> UpdateSettings:
    """持久化版本更新偏好到 config.yaml。"""
    cfg = load_config()
    sec = cfg.setdefault("update", {})
    if not isinstance(sec, dict):
        sec = {}
        cfg["update"] = sec
    if check_on_startup is not None:
        sec["check_on_startup"] = bool(check_on_startup)
    if auto_download is not None:
        sec["auto_download"] = bool(auto_download)
    if install_dir is not None:
        sec["install_dir"] = str(install_dir).strip()
    if skipped_version is not None:
        sec["skipped_version"] = normalize_version(skipped_version)
    save_config(cfg)
    return load_update_settings()


def effective_install_dir(install_dir: str | Path | None = None) -> Path:
    """解析更新目标安装目录；未指定时默认使用当前程序根目录。"""
    if install_dir is None:
        raw = load_update_settings().install_dir
    else:
        raw = str(install_dir).strip()
    if not raw:
        return resolve(".")
    return resolve(raw)


def updates_dir() -> Path:
    """暂存已下载更新包的目录（放在 data/updates 下，不污染目标安装目录）。"""
    return resolve("data/updates")


def _pick_asset(assets: list[dict]) -> dict | None:
    if not assets:
        return None
    normalized = [a for a in assets if isinstance(a, dict) and a.get("browser_download_url")]
    if not normalized:
        return None

    def score(asset: dict) -> tuple[int, str]:
        name = str(asset.get("name") or "").lower()
        if name == DEFAULT_EXE_NAME:
            return (0, name)
        if name.endswith(".exe") and ("php-server" in name or "lanstack" in name):
            return (1, name)
        if name.endswith(".exe"):
            return (2, name)
        if name.endswith(".zip") and ("php-server" in name or "lanstack" in name):
            return (3, name)
        if name.endswith(".zip"):
            return (4, name)
        return (9, name)

    best = min(normalized, key=score)
    if score(best)[0] >= 9:
        return None
    return best


def _extract_sha256(asset: dict) -> str:
    digest = str(asset.get("digest") or "").strip()
    if digest.lower().startswith("sha256:"):
        return digest.split(":", 1)[1].strip().lower()
    return ""


def _release_fallback_from_page() -> UpdateCheckResult | None:
    """API 限流（403 rate limit）时退回 releases/latest 网页解析版本号。

    网页无法给出 asset 信息，用户可拿到「有新版本 + 跳转下载页」，
    但不能走应用内下载安装流程（asset_url 为空）。
    """
    import re as _re

    try:
        resp = requests.get(
            f"https://github.com/{GITHUB_REPO}/releases/latest",
            headers={"User-Agent": f"LanStack/{APP_VERSION}"},
            timeout=12,
            allow_redirects=True,
        )
        final_url = str(resp.url)
        m = _re.search(r"/releases/tag/(v?[\d][\w.\-]*)", final_url)
        if not m:
            return None
        version = normalize_version(m.group(1))
        if not version:
            return None
        return UpdateCheckResult(
            current_version=APP_VERSION,
            has_update=is_newer_version(version, APP_VERSION),
            release=ReleaseInfo(
                version=version,
                tag_name=f"v{version}",
                name=f"v{version}",
                notes="",
                published_at="",
                html_url=f"https://github.com/{GITHUB_REPO}/releases/tag/v{version}",
            ),
            checked_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
    except Exception:  # noqa: BLE001 — 网页兜底也失败时交回原错误
        return None


def check_for_update(
    current_version: str = APP_VERSION,
    *,
    api_url: str = LATEST_RELEASE_API,
    timeout: int = 12,
) -> UpdateCheckResult:
    """查询 GitHub 最新 Release 并比较版本；API 限流时自动退回网页解析。"""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"LanStack/{current_version}",
    }
    resp = requests.get(api_url, headers=headers, timeout=timeout)
    if resp.status_code in (403, 429) and "rate limit" in (resp.text or "").lower():
        fallback = _release_fallback_from_page()
        if fallback is not None:
            return fallback
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid release response")

    tag_name = str(data.get("tag_name") or "").strip()
    version = normalize_version(tag_name or str(data.get("name") or ""))
    if not version:
        raise ValueError("Release tag missing")

    asset = _pick_asset(data.get("assets") or [])
    release = ReleaseInfo(
        version=version,
        tag_name=tag_name or f"v{version}",
        name=str(data.get("name") or tag_name or version).strip(),
        notes=str(data.get("body") or "").strip(),
        published_at=str(data.get("published_at") or "").strip(),
        html_url=str(data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases/latest"),
        asset_name=str(asset.get("name") or "") if asset else "",
        asset_url=str(asset.get("browser_download_url") or "") if asset else "",
        asset_size=int(asset.get("size") or 0) if asset else 0,
        sha256=_extract_sha256(asset) if asset else "",
    )
    checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return UpdateCheckResult(
        current_version=normalize_version(current_version),
        has_update=is_newer_version(release.version, current_version),
        release=release,
        checked_at=checked_at,
    )


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _verify_downloaded_file(path: Path, release: ReleaseInfo) -> bool:
    if not path.is_file():
        return False
    size = path.stat().st_size
    if size <= 0:
        return False
    if release.asset_size > 0 and size != release.asset_size:
        return False
    if release.sha256 and _file_sha256(path) != release.sha256.lower():
        return False
    suffix = path.suffix.lower()
    if suffix == ".exe":
        with path.open("rb") as f:
            if f.read(2) != b"MZ":
                return False
    elif suffix == ".zip":
        if not zipfile.is_zipfile(path):
            return False
    return True


def package_path_for(release: ReleaseInfo) -> Path:
    name = Path(release.asset_name or DEFAULT_EXE_NAME).name
    ver_dir = re.sub(r"[^A-Za-z0-9._-]+", "_", release.version or "latest")
    return updates_dir() / ver_dir / name


def cached_download_path(release: ReleaseInfo) -> Path | None:
    if not release.asset_name and not release.asset_url:
        return None
    candidate = package_path_for(release)
    if _verify_downloaded_file(candidate, release):
        return candidate
    return None


def download_update(
    release: ReleaseInfo,
    *,
    progress: ProgressFn | None = None,
    cancel=None,
) -> Path:
    """下载更新包到暂存目录并做基本完整性校验。"""
    if not release.asset_url:
        raise RuntimeError("当前 Release 未提供可直接下载的安装包，请前往发布页手动下载。")

    dest = package_path_for(release)
    if _verify_downloaded_file(dest, release):
        if progress:
            size = dest.stat().st_size
            progress(size, size, 0.0, 0.0)
        return dest

    dest.parent.mkdir(parents=True, exist_ok=True)
    download(release.asset_url, dest, progress=progress, cancel=cancel)
    if not _verify_downloaded_file(dest, release):
        dest.unlink(missing_ok=True)
        raise RuntimeError(f"下载的更新包校验失败：{dest.name}")
    return dest


def is_self_running_exe(target_exe: Path | None) -> bool:
    """判断目标 exe 是否正好是当前正在运行的打包 exe。"""
    if target_exe is None or not getattr(sys, "frozen", False):
        return False
    try:
        return Path(sys.executable).resolve() == target_exe.resolve()
    except OSError:
        return False


def _target_exe_name(package_name: str) -> str:
    lower = package_name.lower()
    if lower.endswith(".exe") and ("php-server" in lower or "lanstack" in lower):
        return DEFAULT_EXE_NAME
    return package_name


def _safe_extract_zip(
    zip_path: Path,
    dest_dir: Path,
    *,
    skip_user_dirs: bool = True,
    existing_root: Path | None = None,
) -> Path | None:
    """把更新压缩包解压到 dest_dir；防止路径穿越并保护既有 config/ 与 data/。"""
    dest_resolved = dest_dir.resolve()
    check_root = existing_root or dest_dir
    with zipfile.ZipFile(zip_path) as zf:
        names = [m.filename.replace("\\", "/").lstrip("/") for m in zf.infolist() if m.filename]
        non_empty = [n for n in names if n and not n.endswith("/")]
        strip_prefix = ""
        if non_empty:
            first_parts = {n.split("/", 1)[0] for n in non_empty}
            if len(first_parts) == 1 and all("/" in n for n in non_empty):
                sole = next(iter(first_parts))
                if sole.lower() not in {"config", "data", "assets"}:
                    strip_prefix = sole + "/"

        found_exe: Path | None = None
        for member in zf.infolist():
            raw = member.filename.replace("\\", "/").lstrip("/")
            if strip_prefix and raw.startswith(strip_prefix):
                rel = raw[len(strip_prefix) :]
            else:
                rel = raw
            if not rel or rel.endswith("/"):
                continue
            rel_path = Path(rel)
            if rel_path.is_absolute() or ".." in rel_path.parts or ":" in rel_path.parts[0]:
                raise ValueError(f"压缩包包含不安全路径: {member.filename}")
            if skip_user_dirs and rel_path.parts[0].lower() in {"config", "data"}:
                if (check_root / rel_path).exists():
                    continue
            target = (dest_dir / rel_path).resolve()
            if dest_resolved not in target.parents and target != dest_resolved:
                raise ValueError(f"压缩包路径超出目标目录: {member.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            if target.name.lower() == DEFAULT_EXE_NAME:
                found_exe = target
            elif found_exe is None and target.suffix.lower() == ".exe":
                found_exe = target
    return found_exe


def _copy_user_config(src_root: Path, dst_root: Path) -> int:
    """迁移配置到指定新目录时复制缺失的 config/ 与 data/sites/ 文件（不覆盖目标已有文件）。"""
    copied = 0
    for rel_sub in (Path("config"), Path("data") / "sites"):
        src_dir = src_root / rel_sub
        if not src_dir.is_dir():
            continue
        for item in src_dir.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(src_root)
            dst_file = dst_root / rel
            if dst_file.exists():
                continue
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst_file)
            copied += 1
    return copied


def _ps_quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


# PyInstaller onefile 启动时会给子进程注入这些变量，让子进程复用「父进程的」解压目录（_MEIxxxx）。
# 自更新助手 / 重启的新版进程若继承它们，旧进程退出时父引导器会把旧 _MEI 目录删掉，
# 新进程就会报 “Failed to load Python DLL ...\_MEIxxxx\python39.dll: 找不到指定的模块”。
_PYINSTALLER_ENV_KEYS = (
    "_MEIPASS2",
    "_PYI_APPLICATION_HOME_DIR",
    "_PYI_ARCHIVE_FILE",
    "_PYI_PARENT_PROCESS_LEVEL",
    "_PYI_SPLASH_IPC",
)


def relaunch_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """给自更新助手与重启的新进程用的环境变量：剔除 PyInstaller onefile 的 _MEI 复用变量。"""
    env = dict(os.environ if base is None else base)
    drop = {k.lower() for k in _PYINSTALLER_ENV_KEYS}
    for key in [k for k in env if k.lower() in drop]:
        env.pop(key, None)
    return env


def update_result_path() -> Path:
    """自更新结果文件路径（助手脚本写入，下次启动读取并提示）。"""
    return updates_dir() / "update_result.json"


def take_last_update_result() -> dict | None:
    """读取并清除上次自更新结果（成功/失败都只提示一次）。"""
    path = update_result_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        path.unlink(missing_ok=True)
        return None
    path.unlink(missing_ok=True)
    return data if isinstance(data, dict) else None


def _list_processes_by_name(name: str) -> list[dict]:
    """用 CIM 枚举指定 exe 名的进程，返回 [{pid, path, cmdline}]；查询失败返回空。

    注意先强制 PS 输出编码为 UTF-8：PowerShell 5.1 在中文系统默认输出 GBK，
    按管道解码会把含中文的 ExecutablePath 解成乱码，导致路径比对永远失败、
    检测不到任何实例。
    """
    try:
        out = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                "Get-CimInstance Win32_Process -Filter \"Name='" + name + "'\" "
                "| ForEach-Object { \"$($_.ProcessId)|$($_.ExecutablePath)|$($_.CommandLine)\" }",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    result: list[dict] = []
    for line in out.stdout.splitlines():
        pid_s, sep1, rest = line.partition("|")
        path, sep2, cmdline = rest.partition("|")
        if sep1 and sep2 and pid_s.strip().isdigit():
            result.append({"pid": int(pid_s), "path": path.strip(), "cmdline": cmdline.strip()})
    return result


def _same_path(a: str, b: Path) -> bool:
    if not a:
        return False
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return a.lower() == str(b).lower()


def running_instances_of(
    exe: Path | None = None,
    *,
    exclude_pid: int | set[int] | None = None,
) -> list[dict]:
    """枚举与 exe 同一路径、仍在运行的实例（默认排除自身及其引导进程）。

    v0.3.3 起 MCP 客户端会拉起 `php-server.exe --mcp-http`，这些进程同样占用
    exe 文件，是「主窗口已关闭但替换失败」的常见来源，安装前需要先提示用户关闭。
    """
    if exe is None:
        if not getattr(sys, "frozen", False):
            return []
        exe = Path(sys.executable)
    exe = Path(exe)
    if exclude_pid is None:
        excluded = {os.getpid(), os.getppid()}
    elif isinstance(exclude_pid, int):
        excluded = {exclude_pid}
    else:
        excluded = set(exclude_pid)
    return [
        info
        for info in _list_processes_by_name(exe.name)
        if info["pid"] not in excluded and _same_path(info["path"], exe)
    ]


def prepare_self_update(
    payload_dir: Path,
    target_dir: Path,
    target_exe: Path,
    *,
    relaunch: bool = True,
    pid: int | None = None,
    version: str = "",
    result_path: Path | None = None,
) -> Path:
    """生成退出后执行的 PowerShell 自更新脚本，解决 Windows 下无法覆盖运行中 exe 的限制。

    脚本行为：
    - 最长等 5 分钟，直到主进程与所有同路径实例（含 MCP 拉起的 --mcp-http 进程）都退出
    - 超时 / 拷贝失败：写结果文件（下次启动经 take_last_update_result 提示）→ 清理 → exit 1
    - 拷贝成功：先写成功结果 → 尝试重启（失败不影响更新）→ 清理暂存目录与脚本
    """
    wait_pid = pid if pid is not None else os.getpid()
    script_path = updates_dir() / f"apply_update_{wait_pid}.ps1"
    script_path.parent.mkdir(parents=True, exist_ok=True)
    res_path = Path(result_path) if result_path is not None else update_result_path()

    relaunch_block = (
        f"try {{\n"
        f"    if (Test-Path -LiteralPath {_ps_quote(target_exe)}) {{\n"
        f"        Start-Process -FilePath {_ps_quote(target_exe)} -WorkingDirectory {_ps_quote(target_dir)}\n"
        f"    }}\n"
        f"}} catch {{ }}  # 重启失败（如被杀毒拦截）不影响更新结果，清理照常执行\n"
        if relaunch
        else ""
    )

    script = f"""$ErrorActionPreference = 'Stop'
# 清掉 PyInstaller onefile 的 _MEI 复用变量：旧进程退出会删掉旧 _MEI 目录，
# 若新版进程继承这些变量就会复用已删除的目录，报 Failed to load Python DLL
foreach ($k in @('_MEIPASS2','_PYI_APPLICATION_HOME_DIR','_PYI_ARCHIVE_FILE','_PYI_PARENT_PROCESS_LEVEL','_PYI_SPLASH_IPC')) {{
    Remove-Item -LiteralPath ("Env:" + $k) -ErrorAction SilentlyContinue
}}
$waitPid = {wait_pid}
$sourceDir = {_ps_quote(payload_dir)}
$targetDir = {_ps_quote(target_dir)}
$targetExe = {_ps_quote(target_exe)}
$scriptPath = {_ps_quote(script_path)}
$resultPath = {_ps_quote(res_path)}
$exeName = Split-Path -Leaf $targetExe

function Write-Result([string]$status, [string]$detail) {{
    $obj = [ordered]@{{ status = $status; version = {_ps_quote(version)}; detail = $detail; finished_at = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') }}
    try {{
        $obj | ConvertTo-Json -Compress | Set-Content -LiteralPath $resultPath -Encoding UTF8
    }} catch {{ }}
}}

function Remove-Staging {{
    Remove-Item -LiteralPath $sourceDir -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $scriptPath -Force -ErrorAction SilentlyContinue
}}

# 最长等待 5 分钟（1200 x 250ms）：等主进程与所有同路径实例退出
# （MCP 客户端拉起的 --mcp-http 进程同样锁住 exe，必须一并等待）。
# 超时说明仍有实例未退出，放弃本次安装，绝不带锁强拷贝（必然失败且无提示）。
$timedOut = $true
for ($i = 0; $i -lt 1200; $i++) {{
    $others = @(Get-CimInstance Win32_Process -Filter "Name='$exeName'" -ErrorAction SilentlyContinue |
        Where-Object {{ $_.ExecutablePath -and ($_.ExecutablePath -ieq $targetExe) }})
    $mainGone = -not (Get-Process -Id $waitPid -ErrorAction SilentlyContinue)
    if ($mainGone -and $others.Count -eq 0) {{
        $timedOut = $false
        break
    }}
    Start-Sleep -Milliseconds 250
}}
Start-Sleep -Milliseconds 300

if ($timedOut) {{
    # 超时要区分原因：主窗口还活着（比如提示框停留过久没点确定）
    # 和主窗口已关但其它实例仍占用 exe，给用户的提示不同。
    if (Get-Process -Id $waitPid -ErrorAction SilentlyContinue) {{
        Write-Result 'timeout' '主窗口超过 5 分钟未关闭，本次更新已取消'
    }} else {{
        Write-Result 'timeout' '其它实例（如 MCP 客户端拉起的 --mcp-http 进程）持续占用程序文件，本次更新已取消'
    }}
    Remove-Staging
    exit 1
}}

for ($attempt = 0; $attempt -lt 10; $attempt++) {{
    try {{
        Copy-Item -Path (Join-Path $sourceDir '*') -Destination $targetDir -Recurse -Force
        Write-Result 'success' ''
        break
    }} catch {{
        if ($attempt -eq 9) {{
            Write-Result 'copy_failed' ('替换文件失败: ' + $_.Exception.Message)
            Remove-Staging
            exit 1
        }}
        Start-Sleep -Milliseconds 500
    }}
}}

{relaunch_block}
Remove-Staging
"""
    script_path.write_text(script, encoding="utf-8-sig")
    return script_path


def launch_self_update_helper(script_path: Path) -> None:
    """以无窗口独立后台进程启动 PowerShell 自更新脚本。

    注意：不能叠加 DETACHED_PROCESS —— 实测（Windows 11 / PowerShell 5.1）下
    控制台程序以分离模式启动时 `-File` 脚本会静默不执行（进程秒退、退出码 0），
    只用 CREATE_NO_WINDOW 即可无窗口运行且脚本正常生效。
    """
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_path),
        ],
        creationflags=creation_flags,
        close_fds=True,
        env=relaunch_env(),
    )


def launch_installed_app(target_exe: Path) -> None:
    """独立启动指定目录下的新版程序。

    必须传入剔除 _MEIPASS2 等变量后的环境：否则新版 exe 会继承旧进程的 _MEI 目录，
    旧进程退出后目录被删，新版直接报 “Failed to load Python DLL”。
    """
    creation_flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0
    )
    subprocess.Popen(
        [str(target_exe)],
        cwd=str(target_exe.parent),
        creationflags=creation_flags,
        close_fds=True,
        env=relaunch_env(),
    )


def install_update(
    package_path: Path,
    install_dir: str | Path | None = None,
    *,
    copy_config: bool = False,
    relaunch: bool = True,
    launch_detached: bool = True,
    version: str = "",
) -> InstallResult:
    """把已下载更新包安装到指定目录（不同目录直接安装；替换运行中 exe 走自更新脚本）。"""
    pkg = Path(package_path)
    if not pkg.is_file():
        raise FileNotFoundError(f"更新包不存在: {pkg}")

    target_dir = effective_install_dir(install_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    suffix = pkg.suffix.lower()

    if suffix == ".zip":
        self_exe = target_dir / DEFAULT_EXE_NAME
        if is_self_running_exe(self_exe):
            stage_dir = Path(tempfile.mkdtemp(prefix="stage_", dir=str(updates_dir())))
            staged_exe = _safe_extract_zip(
                pkg,
                stage_dir,
                skip_user_dirs=True,
                existing_root=target_dir,
            )
            if staged_exe is None:
                staged_exe = stage_dir / DEFAULT_EXE_NAME
            script = prepare_self_update(
                stage_dir,
                target_dir,
                self_exe,
                relaunch=relaunch,
                version=version,
            )
            if launch_detached:
                launch_self_update_helper(script)
            return InstallResult(
                mode="self_replace",
                target_dir=target_dir,
                target_exe=self_exe,
                needs_restart=True,
                relaunched=False,
                helper_script=script,
            )

        target_exe = _safe_extract_zip(pkg, target_dir, skip_user_dirs=True)
    else:
        exe_name = _target_exe_name(pkg.name)
        target_exe = target_dir / exe_name
        if is_self_running_exe(target_exe):
            stage_dir = Path(tempfile.mkdtemp(prefix="stage_", dir=str(updates_dir())))
            shutil.copy2(pkg, stage_dir / exe_name)
            script = prepare_self_update(
                stage_dir,
                target_dir,
                target_exe,
                relaunch=relaunch,
                version=version,
            )
            if launch_detached:
                launch_self_update_helper(script)
            return InstallResult(
                mode="self_replace",
                target_dir=target_dir,
                target_exe=target_exe,
                needs_restart=True,
                relaunched=False,
                helper_script=script,
            )

        tmp_exe = target_dir / f".{exe_name}.tmp"
        try:
            shutil.copy2(pkg, tmp_exe)
            tmp_exe.replace(target_exe)
        except PermissionError as exc:
            tmp_exe.unlink(missing_ok=True)
            raise RuntimeError(
                f"无法写入目标文件 {target_exe}，请先关闭该目录中正在运行的程序。"
            ) from exc
        except BaseException:
            tmp_exe.unlink(missing_ok=True)
            raise

    copied = 0
    src_root = resolve(".")
    if copy_config and target_dir.resolve() != src_root.resolve():
        copied = _copy_user_config(src_root, target_dir)

    relaunched = False
    if relaunch and launch_detached and target_exe is not None and target_exe.is_file():
        launch_installed_app(target_exe)
        relaunched = True

    return InstallResult(
        mode="direct",
        target_dir=target_dir,
        target_exe=target_exe,
        needs_restart=False,
        relaunched=relaunched,
        copied_config_files=copied,
    )
