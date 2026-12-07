"""Read a Dockerfile and a compose file the way a reviewer would.

Brahma has ``docker-devops``. What that usually means in practice is "write a
Dockerfile", and a generated Dockerfile is a guess. What can be checked instead
is the part that bites: the handful of decisions that make an image either
reproducible and small, or a slow, unauditable thing that behaves differently
each build.

The findings are the ones that have a mechanism behind them:

* **No ``USER``.** The process runs as root inside the container. Every file it
  writes is owned by root, and a container escape starts from root.
* **``FROM`` without a digest or a specific tag.** ``latest`` is not a version;
  the base image changes under you and the build stops being reproducible.
* **``ADD`` where ``COPY`` would do.** ``ADD`` unpacks archives and fetches
  URLs — a remote fetch in a build is a dependency nobody pinned.
* **``apt-get install`` without ``--no-install-recommends`` and without a
  cleanup in the same layer.** The layer keeps the apt cache, and the image
  carries tens of megabytes nobody wanted.
* **``COPY . .`` before installing dependencies.** Every source edit busts the
  dependency layer, so a one-line change reinstalls the world.
* **``pip install`` without a pin or a lock file.** Same problem as ``latest``.
* **A secret in an ``ENV`` or ``ARG``.** It is in the image history forever.
* **``curl … | sh``.** An unpinned remote script executed as root.

For compose, the ones that matter:

* **``privileged: true``** or a mount of the Docker socket — the container can
  take over the host, and that is rarely what was meant.
* **A database port published to ``0.0.0.0``** — reachable from the network.
* **``latest`` image.**
* **No ``restart`` policy** on a service that is supposed to stay up.

Everything here reads text. Nothing runs ``docker``; nothing needs a daemon;
nothing pulls an image. A checker that needs the daemon cannot run in CI, and a
checker that cannot run in CI does not get run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}

#: `FROM base AS name`, `FROM --platform=... base`
FROM_LINE = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(?P<image>\S+)(?:\s+AS\s+(?P<alias>\S+))?", re.IGNORECASE)
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")

#: Values that are fine after `=` in an ENV only if they are obviously not a key.
SECRET_NAME = re.compile(
    r"(password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|"
    r"hasło|klucz|token|sekret)", re.IGNORECASE
)

#: Base images where a USER line is meaningless: `scratch` has no shell and no
#: user database. Flagging it is a finding nobody can act on.
NO_USER_EXEMPT = ("scratch",)

#: The order findings are shown in when their severity is equal. Root first,
#: because it is one line and changes what every later write owns; a leaked
#: secret second, because it is already in history and needs a rotation, not an
#: edit.
CODE_ORDER = {
    "runs-as-root": 0, "secret-in-build-arg": 1, "privileged-container": 2,
    "docker-socket-mount": 3, "curl-pipe-shell": 4, "add-remote-url": 5,
    "unindexed-foreign-key": 6, "no-primary-key": 7, "floating-base-image": 8,
    "floating-image": 9,
}


@dataclass
class Finding:
    severity: str
    code: str
    where: str  # "Dockerfile:12" or "compose service: db"
    message: str
    fix: str = ""

    def to_dict(self) -> Dict[str, Any]:
        payload = {"severity": self.severity, "code": self.code, "where": self.where,
                   "message": self.message}
        if self.fix:
            payload["fix"] = self.fix
        return payload


@dataclass
class Image:
    """One build stage. A multi-stage file is several of these."""
    alias: str = ""
    base: str = ""
    lines: List[str] = field(default_factory=list)
    start: int = 0

    @property
    def is_final(self) -> bool:
        return not self.alias


def parse_dockerfile(text: str) -> List[Image]:
    """Split a Dockerfile into stages, keeping line numbers for the report."""
    stages: List[Image] = []
    current: Optional[Image] = None
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = FROM_LINE.match(stripped)
        if match:
            current = Image(alias=(match.group("alias") or ""), base=match.group("image"), start=number)
            stages.append(current)
            continue
        if current is None:
            # Instructions before the first FROM are invalid, but being tolerant
            # here beats crashing on a file we were asked to review.
            current = Image(base="", start=number)
            stages.append(current)
        current.lines.append(f"{number}\t{stripped}")
    return stages


def _join_continuations(lines: List[str]) -> List[str]:
    """`12\tRUN foo \\\n13\t  && bar` becomes one logical line starting at 12."""
    joined: List[str] = []
    buffer = ""
    start = ""
    for line in lines:
        number, instruction = line.split("\t", 1)
        if not buffer:
            start = number
        buffer = (buffer + " " + instruction).strip() if buffer else instruction
        if buffer.endswith("\\"):
            buffer = buffer[:-1].rstrip()
            continue
        joined.append(f"{start}\t{buffer}")
        buffer = ""
    if buffer:
        joined.append(f"{start}\t{buffer}")
    return joined


def inspect_dockerfile(text: str, *, name: str = "Dockerfile") -> List[Finding]:
    """Every finding for one Dockerfile."""
    findings: List[Finding] = []
    stages = parse_dockerfile(text)

    has_user = False
    for stage in stages:
        # A `RUN` continued with a trailing backslash is one instruction and one
        # layer. Checking line by line made `apt-get update` look unpaired with
        # the `rm -rf /var/lib/apt/lists` two lines below it.
        stage.lines = _join_continuations(stage.lines)
        where = f"{name}:{stage.start}"
        base = stage.base.lower()
        if base and base not in NO_USER_EXEMPT:
            if not DIGEST.search(stage.base):
                tag = stage.base.rsplit(":", 1)[-1] if ":" in stage.base else ""
                if not tag or tag == "latest":
                    findings.append(Finding(
                        severity="warning", code="floating-base-image", where=where,
                        message=f"obraz bazowy {stage.base!r} bez konkretnego tagu ani digestu — "
                                f"build przestaje być powtarzalny",
                        fix="przypnij digest: FROM python:3.12-slim@sha256:…",
                    ))
        for line in stage.lines:
            number, instruction = line.split("\t", 1)
            upper = instruction.upper()
            at = f"{name}:{number}"
            if upper.startswith("USER"):
                has_user = True
            if upper.startswith("ADD "):
                target = instruction[4:].strip()
                if "://" in target:
                    findings.append(Finding(
                        severity="error", code="add-remote-url", where=at,
                        message="ADD pobiera plik z sieci — zależność, której nikt nie przypiął",
                        fix="pobierz poza obrazem i COPY, albo przypnij sumę kontrolną",
                    ))
                elif target.split()[0].endswith((".tar", ".tar.gz", ".tgz", ".zip")):
                    findings.append(Finding(
                        severity="info", code="add-archive", where=at,
                        message="ADD rozpakowuje archiwum — jeśli to nie było zamierzone, COPY jest jaśniejsze",
                        fix="COPY, jeśli nie chcesz rozpakowania",
                    ))
                else:
                    findings.append(Finding(
                        severity="info", code="add-instead-of-copy", where=at,
                        message="ADD z lokalnym plikiem — COPY robi dokładnie to samo i mówi to wprost",
                        fix="użyj COPY",
                    ))
            if upper.startswith("RUN") and "apt-get install" in instruction:
                if "--no-install-recommends" not in instruction:
                    findings.append(Finding(
                        severity="warning", code="apt-recommends", where=at,
                        message="apt-get install bez --no-install-recommends wciąga pakiet i jego "
                                "rekomendacje, których nie użyjesz",
                        fix="apt-get install -y --no-install-recommends …",
                    ))
                if "rm -rf /var/lib/apt/lists" not in instruction and "apt-get clean" not in instruction:
                    findings.append(Finding(
                        severity="warning", code="apt-cache-in-layer", where=at,
                        message="apt-get bez czyszczenia list w TEJ SAMEJ warstwie — cache zostaje w obrazie",
                        fix="… && rm -rf /var/lib/apt/lists/*",
                    ))
            if upper.startswith("RUN") and re.search(r"curl\s[^|]*\|\s*(ba)?sh", instruction):
                findings.append(Finding(
                    severity="error", code="curl-pipe-shell", where=at,
                    message="pobierz-i-wykonaj: skrypt z sieci uruchomiony bez przypięcia",
                    fix="pobierz, sprawdź sumę, potem uruchom",
                ))
            if upper.startswith("RUN") and "pip install" in instruction:
                if "--no-cache-dir" not in instruction:
                    findings.append(Finding(
                        severity="info", code="pip-cache-in-layer", where=at,
                        message="pip install bez --no-cache-dir zostawia koła w warstwie",
                        fix="pip install --no-cache-dir …",
                    ))
                # `pip install .` installs the project being built; its own
                # version is not a supply-chain pin. Only an install that
                # reaches outside the build context counts.
                local_only = re.fullmatch(
                    r"RUN pip install (--[\w-]+ )*[.]( /\S+)?( &&.*)?",
                    instruction.strip(), re.IGNORECASE)
                if not local_only and not re.search(
                        r"(==|requirements|poetry\.lock|uv\.lock|Pipfile\.lock|--no-deps)", instruction):
                    findings.append(Finding(
                        severity="warning", code="unpinned-pip", where=at,
                        message="pip install bez przypięcia wersji — build zależy od tego, co jest w PyPI dzisiaj",
                        fix="pip install -r requirements.lock albo ==wersja",
                    ))
            if upper.startswith(("ENV ", "ARG ")):
                declaration = instruction.split(None, 1)[1] if " " in instruction else ""
                # ENV/ARG values are in the image metadata for anyone who pulls it.
                for piece in re.split(r"\s+", declaration):
                    if "=" in piece:
                        key, _, value = piece.partition("=")
                        if SECRET_NAME.search(key) and value and not value.startswith("$"):
                            findings.append(Finding(
                                severity="error", code="secret-in-build-arg", where=at,
                                message=f"{key} ma wartość wpisaną w plik — zostaje w historii obrazu na zawsze",
                                fix="BuildKit secret mount, albo ENV tylko z nazwą zmiennej",
                            ))
            if upper.startswith("COPY") and re.search(r"COPY\s+(--\S+\s+)*\.\s+", instruction):
                # `COPY . .` before the dependency install is the classic
                # cache-buster: every source edit reinstalls everything.
                after = "\n".join(stage.lines[stage.lines.index(line) + 1:])
                if re.search(r"(pip install|npm (ci|install)|apt-get install|go mod download)", after):
                    findings.append(Finding(
                        severity="warning", code="copy-before-install", where=at,
                        message="COPY . przed instalacją zależności — każda zmiana w źródłach "
                                "unieważnia warstwę z zależnościami",
                        fix="najpierw COPY manifestu i instalacja, potem COPY reszty",
                    ))
            if upper.startswith("EXPOSE") and re.search(r"\b(22|2375|2376)\b", instruction):
                findings.append(Finding(
                    severity="warning", code="expose-sensitive-port", where=at,
                    message="wystawiony port administracyjny (SSH albo Docker API) — "
                            "to zwykle otwarte drzwi",
                    fix="usuń, jeśli nie jest naprawdę potrzebny",
                ))

    # `scratch` has no shell and no user to drop to; demanding USER there would
    # be a finding that can never be fixed.
    real_stages = [s for s in stages if s.base.lower().split(":")[0] not in NO_USER_EXEMPT]
    if real_stages and not has_user:
        findings.append(Finding(
            severity="error", code="runs-as-root", where=f"{name}:1",
            message="brak USER — proces działa jako root w kontenerze, a każdy zapisany plik jest roota",
            fix="USER appuser (po utworzeniu go i zmianie właściciela katalogu pracy)",
        ))
    return sorted(findings, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9),
                                           CODE_ORDER.get(f.code, 50), f.where))


# ── compose ───────────────────────────────────────────────────────────
def _simple_yaml(text: str) -> Dict[str, Any]:
    """A reader for the compose subset that matters: nested maps and lists.

    A real YAML parser is a dependency; compose files use a small, regular
    subset. The first version created a `{}` for a key with no value and then
    skipped every `- ` item under it, so `ports:` and `volumes:` came back empty
    and two findings never fired. This one decides list-versus-map by looking at
    the next indented line.
    """
    lines = [
        (len(raw) - len(raw.lstrip()), raw.strip())
        for raw in text.splitlines()
        if raw.strip() and not raw.strip().startswith("#")
    ]
    if not lines:
        return {}

    def parse(index: int, indent: int) -> Tuple[Any, int]:
        # A list if the first line at this indent starts with "- ".
        if index < len(lines) and lines[index][0] == indent and lines[index][1].startswith("- "):
            items: List[Any] = []
            while index < len(lines) and lines[index][0] == indent and lines[index][1].startswith("- "):
                item = lines[index][1][2:].strip()
                index += 1
                # `5432:5432` and `a:/b` are scalars with a colon, not maps.
                # Deciding by "contains a colon and the value is numeric" turned
                # a published port into a mapping and the port check never ran.
                is_mapping = (
                    ":" in item
                    and not item.startswith(("'", '"'))
                    and not re.match(r"^[^:\s]+:\d+(:\d+)?$", item)
                    and not item.startswith("/")
                )
                if is_mapping:
                    key, _, value = item.partition(":")
                    entry: Dict[str, Any] = {}
                    if value.strip():
                        entry[key.strip()] = _scalar(value.strip())
                    else:
                        # The item continues on the following, deeper lines.
                        nested, index = parse(index, lines[index][0] if index < len(lines) else indent + 2)
                        entry[key.strip()] = nested
                    # Sibling keys of the same list item.
                    while index < len(lines) and lines[index][0] > indent and not lines[index][1].startswith("- "):
                        sub_key, _, sub_value = lines[index][1].partition(":")
                        if sub_value.strip():
                            entry[sub_key.strip()] = _scalar(sub_value.strip())
                            index += 1
                        else:
                            index += 1
                            nested, index = parse(index, lines[index][0] if index < len(lines) else indent + 2)
                            entry[sub_key.strip()] = nested
                    items.append(entry)
                else:
                    items.append(_scalar(item))
            return items, index

        mapping: Dict[str, Any] = {}
        while index < len(lines) and lines[index][0] >= indent:
            current_indent, stripped = lines[index]
            if current_indent > indent:
                # Stray deeper line with no key above it: skip, do not guess.
                index += 1
                continue
            if ":" not in stripped:
                index += 1
                continue
            key, _, value = stripped.partition(":")
            key, value = key.strip(), value.strip()
            index += 1
            if value:
                mapping[key] = _scalar(value)
                continue
            if index < len(lines) and lines[index][0] > current_indent:
                nested, index = parse(index, lines[index][0])
                mapping[key] = nested
            else:
                mapping[key] = {}
        return mapping, index

    document, _ = parse(0, lines[0][0])
    return document if isinstance(document, dict) else {}


def _scalar(value: str) -> Any:
    value = value.strip()
    if value in ("true", "True"):
        return True
    if value in ("false", "False"):
        return False
    if re.fullmatch(r"-?\d+", value):
        return int(value)
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]
    if value.startswith("[") and value.endswith("]"):
        return [_scalar(part) for part in value[1:-1].split(",") if part.strip()]
    return value


def _promote_lists(node: Any) -> Any:
    if isinstance(node, dict):
        promoted = {key: _promote_lists(value) for key, value in node.items()}
        return promoted
    return node


def _as_list(value: Any) -> List[Any]:
    """A compose list, whether it arrived as a list or as a `ports: ["a"]` scalar."""
    if isinstance(value, list):
        return value
    if value in (None, "", {}):
        return []
    return [value]


def inspect_compose(text: str, *, name: str = "compose.yaml") -> List[Finding]:
    findings: List[Finding] = []
    try:
        document = _simple_yaml(text)
    except Exception as exc:  # a broken file must be a finding, not a traceback
        return [Finding(severity="error", code="unreadable-compose", where=name,
                        message=f"nie da się przeczytać: {exc}")]

    services = document.get("services") or {}
    if not isinstance(services, dict) or not services:
        return [Finding(severity="warning", code="no-services", where=name,
                        message="brak sekcji services — nie ma czego uruchomić")]

    for service_name, service in services.items():
        if not isinstance(service, dict):
            continue
        where = f"{name}: {service_name}"
        if service.get("privileged") is True:
            findings.append(Finding(
                severity="error", code="privileged-container", where=where,
                message="privileged: true daje kontenerowi dostęp do hosta — to prawie nigdy nie jest potrzebne",
                fix="usuń, dodaj tylko potrzebne capability",
            ))
        image = str(service.get("image") or "")
        if image and (":" not in image or image.endswith(":latest")):
            findings.append(Finding(
                severity="warning", code="floating-image", where=where,
                message=f"obraz {image!r} bez konkretnego tagu — 'latest' zmienia się pod tobą",
                fix="przypnij wersję albo digest",
            ))
        volumes = _as_list(service.get("volumes"))
        for volume in volumes:
                if "/var/run/docker.sock" in str(volume):
                    findings.append(Finding(
                        severity="error", code="docker-socket-mount", where=where,
                        message="montowanie gniazda Dockera daje kontenerowi kontrolę nad hostem",
                        fix="jeśli naprawdę trzeba: read-only, albo pośrednik z ograniczonym API",
                    ))
        ports = _as_list(service.get("ports"))
        for port in ports:
                text_port = str(port)
                # `5432:5432` binds 0.0.0.0; `127.0.0.1:5432:5432` does not.
                if re.match(r"^\d+:\d+$", text_port) and text_port.split(":")[0] in (
                        "5432", "3306", "27017", "6379", "9200", "11211"):
                    findings.append(Finding(
                        severity="warning", code="database-port-public", where=where,
                        message=f"port {text_port.split(':')[0]} wystawiony na 0.0.0.0 — "
                                f"baza widoczna z sieci",
                        fix=f"127.0.0.1:{text_port} — tylko z hosta",
                    ))
        if not service.get("restart") and str(service.get("image", "")) != "":
            findings.append(Finding(
                severity="info", code="no-restart-policy", where=where,
                message="brak restart — usługa nie wstanie po restarcie hosta",
                fix="restart: unless-stopped",
            ))
    return sorted(findings, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9),
                                           CODE_ORDER.get(f.code, 50), f.where))


# ── the whole job ─────────────────────────────────────────────────────
def audit(path: Any) -> Dict[str, Any]:
    """Find the Dockerfile and the compose file in a directory, or read one file."""
    target = Path(path)
    findings: List[Finding] = []
    seen: List[str] = []

    if target.is_file():
        text = target.read_text(encoding="utf-8", errors="replace")
        seen.append(str(target))
        if target.name.lower().startswith(("compose", "docker-compose")):
            findings.extend(inspect_compose(text, name=target.name))
        else:
            findings.extend(inspect_dockerfile(text, name=target.name))
    elif target.is_dir():
        for candidate in sorted(target.glob("Dockerfile*")):
            if candidate.is_file():
                seen.append(str(candidate))
                findings.extend(inspect_dockerfile(
                    candidate.read_text(encoding="utf-8", errors="replace"), name=candidate.name))
        for pattern in ("compose.y*ml", "docker-compose.y*ml", "compose.yml"):
            for candidate in sorted(target.glob(pattern)):
                if candidate.is_file():
                    seen.append(str(candidate))
                    findings.extend(inspect_compose(
                        candidate.read_text(encoding="utf-8", errors="replace"), name=candidate.name))
    else:
        raise FileNotFoundError(f"nie ma {target}")

    if not seen:
        return {
            "path": str(target),
            "files": [],
            "findings": [],
            "advice": ["Nie ma tu Dockerfile ani compose — nie ma czego sprawdzać. To nie znaczy, że jest dobrze."],
        }
    return {
        "path": str(target),
        "files": seen,
        "findings": [f.to_dict() for f in findings],
        "advice": advise(findings),
    }


def advise(findings: Sequence[Finding]) -> List[str]:
    """What to fix first, and why that one first."""
    steps: List[str] = []
    codes = {f.code for f in findings}
    if "runs-as-root" in codes:
        steps.append(
            "USER dodaj pierwsze: to jedna linia, a zmienia właściciela każdego pliku, "
            "który kontener zapisze, i podnosi poprzeczkę dla każdego, kto się z niego wydostanie."
        )
    if "secret-in-build-arg" in codes:
        steps.append(
            "Sekret wpisany w plik jest w historii obrazu na zawsze — usuń go i unieważnij. "
            "Zmiana wartości w nowym commicie nie usuwa starej z warstw, które ktoś już pobrał."
        )
    if "privileged-container" in codes or "docker-socket-mount" in codes:
        steps.append(
            "privileged i gniazdo Dockera to nie 'więcej uprawnień', to dostęp do hosta. "
            "Sprawdź, czy nie da się tego zastąpić jedną konkretną capability."
        )
    if "floating-base-image" in codes or "floating-image" in codes:
        steps.append(
            "Przypnij obrazy: build, który dziś działa, a jutro nie, kosztuje więcej niż jeden digest do aktualizacji."
        )
    if "copy-before-install" in codes:
        steps.append(
            "Przenieś COPY manifestu przed instalację — to skraca każdy kolejny build z minut do sekund."
        )
    if not steps:
        steps.append("Nie ma ustaleń z tej listy. To znaczy, że te reguły nic nie znalazły — nie, że obraz jest idealny.")
    return steps


def check(path: Any) -> Dict[str, Any]:
    """Read one file or a directory. Never runs docker."""
    return audit(path)
