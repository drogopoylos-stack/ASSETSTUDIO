"""Which game an asset belongs to, so the Catalog can be read one game at a time.

A game is a folder opened in the Workspace (``workspace_roots``). Its worktrees and side folders
count as the same game: ``G:/VEILSPIRE-wt/heroes``, ``G:/VEILSPIRE-sources`` and
``D:/tmp/veilspire-knight`` are all VEILSPIRE. Only a sibling of the game's folder, or a direct
child of a scratch folder (setting ``catalog_scan_dirs``), folds in that way, so a folder called
``tests`` deep inside one game never becomes a game of its own.

For a finished job the answer comes from the first of these that knows:

    1. the ``target_game`` the request carried;
    2. where the file came from: its import path, then the files the job was given;
    3. the conversation that asked for the job (``owner``);
    4. the game's name in the asset's name or tags;
    5. the company its tags keep: a tag that nearly always sits on one game's assets.

A game a person typed in the Catalog is never changed.
"""
from __future__ import annotations

import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable, Optional

from .config import DATA_DIR, settings
from .models import Asset, Job

INSTALL_DIR = Path(__file__).resolve().parents[2]
_SEP = "-_ ."


def _norm(p) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


def _folds(name: str, game: str) -> bool:
    n, g = name.casefold(), game.casefold()
    return n == g or (n.startswith(g) and n[len(g)] in _SEP)


def scan_dirs() -> list[Path]:
    """The scratch folders whose ``<game>-<task>`` children belong to that game."""
    out: list[Path] = []
    for s in settings.get("catalog_scan_dirs") or []:
        p = Path(str(s))
        if p.is_dir():
            out.append(p.resolve())
    return out


class Games:
    """A snapshot of the open games. Build one per pass; it reads the disk once."""

    def __init__(self, roots: Optional[Iterable] = None, scratch: Optional[Iterable] = None):
        if roots is None:
            roots = settings.get("workspace_roots") or []
        self.scratch = [_norm(p) for p in (scan_dirs() if scratch is None else scratch)]
        # name -> its folders. A shorter path wins the spelling: G:\KAPOW over ...\Desktop\kapow.
        self.roots: dict[str, list[str]] = {}
        program_files = [_norm(os.environ[k]) for k in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(k)]
        install = _norm(INSTALL_DIR)
        for raw in sorted((str(r) for r in roots), key=len):
            path = os.path.normpath(raw)
            low = _norm(path)
            name = os.path.basename(path)
            if not name or low == install or _inside(_norm(DATA_DIR), low) \
                    or any(_inside(low, pf) for pf in program_files):
                continue
            parent = os.path.dirname(low)
            known = next((g for g, fs in self.roots.items() if g.casefold() == name.casefold()
                          or (_folds(name, g) and any(os.path.dirname(_norm(f)) == parent for f in fs))), None)
            self.roots.setdefault(known or name, []).append(path)
        self._by_len = sorted(self.roots, key=len, reverse=True)
        self._tags: dict[str, str] = {}

    # -- paths ---------------------------------------------------------------
    def for_path(self, path) -> str:
        low = _norm(path)
        best = ("", 0)
        for game, folders in self.roots.items():
            for f in folders:
                nf = _norm(f)
                if _inside(low, nf) and len(nf) > best[1]:
                    best = (game, len(nf))
        if best[0]:
            return best[0]
        parents = {os.path.dirname(_norm(f)): None for fs in self.roots.values() for f in fs}
        for parent in [*parents, *self.scratch]:
            if not _inside(low, parent) or low == parent:
                continue
            head = low[len(parent):].lstrip("\\/").split(os.sep)[0]
            for game in self._by_len:
                if _folds(head, game) and (parent in self.scratch or any(
                        os.path.dirname(_norm(f)) == parent for f in self.roots[game])):
                    return game
        return ""

    def folders(self) -> list[tuple[str, Path]]:
        """Every folder to look through, with its game: the main folder first, then side folders
        and worktrees, then scratch. That order decides which copy of a model is listed."""
        main, side = [], []
        seen: set[str] = set()
        for game, fs in self.roots.items():
            for f in fs:
                p = Path(f)
                if p.is_dir() and _norm(p) not in seen:
                    seen.add(_norm(p))
                    main.append((game, p))
        parents = {os.path.dirname(os.path.normpath(f)) for fs in self.roots.values() for f in fs}
        for group in (sorted(parents), self.scratch):
            for parent in group:
                try:
                    kids = sorted(e.path for e in os.scandir(parent) if e.is_dir())
                except OSError:
                    continue
                for k in kids:
                    if _norm(k) in seen:
                        continue
                    game = self.for_path(k)
                    if game:
                        seen.add(_norm(k))
                        side.append((game, Path(k)))
        # A root inside another root is walked with it.
        out: list[tuple[str, Path]] = []
        for game, p in main + side:
            if not any(_inside(_norm(p), _norm(q)) for _, q in out):
                out.append((game, p))
        return out

    # -- assets --------------------------------------------------------------
    def for_owner(self, owner: str) -> str:
        """`g--GROTESQUE` (Claude's id of a project folder) -> GROTESQUE."""
        low = (owner or "").casefold()
        if not low:
            return ""
        best = ("", 0)
        for game, folders in self.roots.items():
            for f in folders:
                slug = re.sub(r"[^a-z0-9]", "-", os.path.normpath(f).casefold())
                if (low == slug or low.startswith(slug + "-")) and len(slug) > best[1]:
                    best = (game, len(slug))
        return best[0]

    def for_words(self, name: str, tags: Iterable[str]) -> str:
        text = " %s " % re.sub(r"[^\w]+", " ", (name or "").casefold())
        for game in self._by_len:
            words = re.sub(r"[^\w]+", " ", game.casefold()).strip()
            if len(words) >= 5 and " %s " % words in text:
                return game
        for tag in tags or []:
            t = tag.casefold().strip()
            for game in self._by_len:
                if len(t) >= 5 and _folds(game, t):          # tag "volleyball", game Volleyball-ULTRA
                    return game
        return ""

    def for_asset(self, asset: Asset, job: Optional[Job] = None) -> str:
        if asset.target_game:
            return self.canonical(asset.target_game)
        paths = [asset.meta.get("imported_from")]
        if job:
            paths += list(job.inputs)
            paths += [v for v in job.params.values() if isinstance(v, str) and len(v) < 1000]
        for p in paths:
            if p and re.match(r"^([A-Za-z]:[\\/]|/)", str(p)):
                game = self.for_path(p)
                if game:
                    return game
        if job:
            game = self.for_owner(job.owner)
            if game:
                return game
        game = self.for_words(asset.name, asset.tags)
        if game:
            return game
        return next((self._tags[t] for t in asset.tags if t in self._tags), "")

    def canonical(self, name: str) -> str:
        return next((g for g in self.roots if g.casefold() == name.casefold()), name)

    def learn_tags(self, assets: Iterable[Asset]) -> None:
        votes: dict[str, Counter] = defaultdict(Counter)
        for a in assets:
            if a.target_game:
                for t in a.tags:
                    votes[t][a.target_game] += 1
        for t, c in votes.items():
            game, n = c.most_common(1)[0]
            if n >= 5 and n >= 0.9 * sum(c.values()):
                self._tags[t] = game


def assign(asset: Asset, job: Optional[Job] = None) -> Asset:
    """Name the game of a new asset. Never raises: an asset with no game is still an asset."""
    try:
        asset.target_game = Games().for_asset(asset, job)
    except Exception as e:                                   # noqa: BLE001
        print(f"[catalog] no game for {asset.id}: {type(e).__name__}: {e}")
    return asset


def backfill() -> int:
    """Name the game of every row that has none. Twice, because the second pass can use the tags
    the first one tied to a game. A picture still called `minimax-h3-image-7.png` gets the name of
    its job, as a model always did."""
    from . import db, library
    games = Games()
    rows = db.list_assets(limit=1_000_000)
    done = 0
    nth: Counter = Counter()
    for a in reversed(rows):                                 # oldest first: "(2)" is the later one
        if a.job_id and a.name == Path(a.path).name:
            job = db.get_job(a.job_id)
            if job and library.name_from_job(a, job, nth[a.job_id]).name != Path(a.path).name:
                db.save_asset(a)
            nth[a.job_id] += 1
    for _ in range(2):
        for a in rows:
            if a.target_game:
                continue
            game = games.for_asset(a, db.get_job(a.job_id) if a.job_id else None)
            if game:
                a.target_game = game
                db.save_asset(a)
                done += 1
        games.learn_tags(rows)
    return done
