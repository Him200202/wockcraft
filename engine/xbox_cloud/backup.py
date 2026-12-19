# Copyright (C) 2026 LotteWS. GNU GPL v3; see LICENSE.
from __future__ import annotations

import copy
from pathlib import Path

from .common import ToolError, canonical, now, read_json, safe_file, sha, write_json
from .errors import CodedError
from .storage import atoms_of, reference_fingerprint


def backup(storage, out, only=None, progress=None, reuse_from=None):
    """Verified backup of the account's containers. `only` (a list of
    fileNames) backs up just those containers: downloading one world
    must not fail -- or take minutes -- because an unrelated world on
    the same account has a broken atom. Default (None) keeps the old
    back-up-everything behaviour for other callers.

    1.0.38 (download stuck on "Backing up world..."): audited, every
    atom download is a titlestorage GET through the native broker's
    ONE lock-serialised pipe (storage.download -> Transport broker
    route; there is no direct blob URL for downloads, unlike upload
    PUTs), so threads here could not overlap the network -- they
    would only queue on that lock. Downloads therefore stay serial
    and honest, but no longer silent: progress(done, total) fires
    per atom of the container being backed up, and a failure names
    the file it died on. Each broker exchange is already bounded
    (native_bridge EXCHANGE_SECONDS, 75 s, stream poisoned on
    timeout); what was unbounded was the user's wait with no count,
    which a world carrying hundreds of pack atoms makes look like a
    hang. No overall cap: a big world legitimately takes minutes,
    and killing it mid-backup would help nobody."""
    out = Path(out).resolve()
    # mkdir without exist_ok deliberately refuses any existing destination.
    out.mkdir(parents=True, exist_ok=False)
    target = copy.deepcopy(storage.target)
    target["xuid"] = storage.identity.xuid
    write_json(out / "title_metadata.json", target)
    containers, pages = storage.list_containers()
    all_containers = containers
    if only is not None:
        wanted = set(only)
        containers = [c for c in containers if c["fileName"] in wanted]
        missing = sorted(wanted - {c["fileName"] for c in containers})
        if missing:
            raise ToolError("Container not found in cloud index: " + ", ".join(missing))
    write_json(out / "container-index.json", pages)
    inventory = {}
    def save(relative, data):
        path = safe_file(out, relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(data)
        inventory[relative] = {"size": len(data), "sha256": sha(data)}
    # 1.0.51 incremental download: an atom reference (id) that the
    # previous local copy already holds is the same bytes by
    # construction -- copy it locally (hash-verified) instead of
    # downloading it again through the serial broker pipe.
    reuse = {}
    if reuse_from:
        try:
            old = verify(reuse_from)
            for c in old['containers']:
                for a in c['atoms']:
                    reuse[a['atom']] = (Path(reuse_from), a)
        except Exception:
            reuse = {}
    records = []
    for index, container in enumerate(containers):
        filename = container["fileName"]
        manifest, response = storage.manifest(filename)
        prefix = f"containers/{index:04d}"
        manifest_path = prefix + "/manifest.raw.json"
        save(manifest_path, response.content)
        record = {"container": container, "manifest_path": manifest_path,
                  "etag": response.headers.get("etag") or container.get("etag"),
                  "manifest_fingerprint": reference_fingerprint(manifest), "atoms": []}
        atoms = atoms_of(manifest)
        if progress:
            progress(0, len(atoms))
        for ai, atom in enumerate(atoms):
            hit = reuse.get(atom["atom"])
            if hit is not None:
                data = safe_file(hit[0], hit[1]['path']).read_bytes()
                if sha(data) != hit[1]['sha256']:
                    hit = None
            if hit is None:
              try:
                data = storage.download(atom["atom"])
              except CodedError as exc:
                  raise CodedError(exc.code, "%s (backing up file %d of %d: %s; "
                                   "backup incomplete, nothing was uploaded)"
                                   % (exc.detail or exc.code, ai + 1, len(atoms),
                                      atom["name"])) from None
              except ToolError as exc:
                  # Original text first: errors.classify matches prefixes.
                  raise ToolError("%s (backing up file %d of %d: %s; backup "
                                  "incomplete, nothing was uploaded)"
                                  % (exc, ai + 1, len(atoms), atom["name"])) from None
            if "size" in atom and atom["size"] != len(data):
                raise ToolError("Atom download size differs from manifest; backup incomplete")
            relative = f"{prefix}/atoms/{ai:04d}.bin"
            save(relative, data)
            record["atoms"].append({**atom, "path": relative, "size": len(data), "sha256": sha(data)})
            if progress:
                progress(ai + 1, len(atoms))
        # Don't certify a mixture of old/new objects if the game synced during backup.
        again, rr = storage.manifest(filename)
        if canonical(again) != canonical(manifest) or (record["etag"] and rr.headers.get("etag") and record["etag"] != rr.headers["etag"]):
            raise ToolError("Container changed while downloading; backup incomplete, retry to a new directory")
        records.append(record)
    latest, _ = storage.list_containers()
    if canonical(latest) != canonical(all_containers):
        raise ToolError("Container index changed during backup; backup incomplete")
    for name in ("title_metadata.json", "container-index.json"):
        raw = (out / name).read_bytes()
        inventory[name] = {"size": len(raw), "sha256": sha(raw)}
    result = {"schema": 1, "complete": True, "created_utc": now(), "target": target,
              "environment": storage.http.audit.environment, "containers": records, "files": inventory}
    write_json(out / "backup.json", result, exclusive=True)
    verify(out)
    return result


def verify(root):
    root = Path(root).resolve()
    result = read_json(root / "backup.json")
    if result.get("schema") != 1 or result.get("complete") is not True or not isinstance(result.get("files"), dict):
        raise ToolError("Backup is incomplete or has an unsupported schema")
    for relative, item in result["files"].items():
        path = safe_file(root, relative)
        raw = path.read_bytes()
        if len(raw) != item["size"] or sha(raw) != item["sha256"]:
            raise ToolError("Backup integrity mismatch: " + relative)
    if read_json(root / "title_metadata.json") != result["target"]:
        raise ToolError("Backup target metadata mismatch")
    names = set()
    for c in result["containers"]:
        name = c["container"]["fileName"]
        if name in names or c["manifest_path"] not in result["files"]:
            raise ToolError("Invalid backup container inventory")
        names.add(name)
        manifest = read_json(safe_file(root, c["manifest_path"]))
        atoms = atoms_of(manifest)
        if c["manifest_fingerprint"] != reference_fingerprint(manifest) or len(atoms) != len(c["atoms"]):
            raise ToolError("Backup manifest/reference mismatch")
        for a, saved in zip(atoms, c["atoms"]):
            if a["name"] != saved["name"] or a["atom"] != saved["atom"]:
                raise ToolError("Backup Atom reference mismatch")
            info = result["files"].get(saved["path"])
            if info != {"size": saved["size"], "sha256": saved["sha256"]}:
                raise ToolError("Backup Atom inventory mismatch")
            if "size" in a and a["size"] != saved["size"]:
                raise ToolError("Backup Atom size mismatch")
    return result


def select_container(backup_data, filename):
    matches = [c for c in backup_data["containers"] if c["container"]["fileName"] == filename]
    if len(matches) != 1:
        raise ToolError("Select one exact container fileName from the backup index")
    return matches[0]
