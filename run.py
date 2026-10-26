"""Поиск бизнесов без нормального сайта (или с плохим сайтом) в 2ГИС → Google Таблица.

    python run.py --city Алматы --niche "стоматология" [--limit 200] [--no-audit]
    python run.py --batch batch.yaml
    python run.py --upload out/leads_....csv
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Any

import yaml

from leadgen.config import ConfigError, Rules, Settings, load_rules, load_settings
from leadgen.models import normalize
from leadgen.qualify import apply_audit, branch_counts, qualify, real_urls
from leadgen.score import score
from leadgen.sheets import append_leads, open_worksheet, read_csv, save_csv, to_row
from leadgen.site_audit import AuditRun, Fetch, audit_sites, http_fetch
from leadgen.sources.twogis_apify import SourceError, fetch_places


@dataclass
class Job:
    city: str
    niche: str
    limit: int


@dataclass
class Summary:
    found: int = 0
    leads: int = 0
    bad_site: int = 0
    real_site: int = 0
    unchecked: int = 0
    chains: int = 0
    broken: int = 0
    added: int = 0
    duplicates: int = 0
    interrupted: bool = False

    def format(self) -> str:
        return (
            f"Найдено {self.found} → лидов {self.leads}, из них с плохим сайтом {self.bad_site} "
            f"(отсеяно: сайт есть {self.real_site}, не проверен {self.unchecked}, "
            f"сети {self.chains}, битые {self.broken}) "
            f"→ новых в таблице {self.added}, дублей {self.duplicates}"
        )


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Парсер лидов из 2ГИС: бизнесы без нормального сайта или с плохим.")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--city", help="город, например Алматы")
    mode.add_argument("--batch", help="YAML со списком {city, niches, limit}")
    mode.add_argument("--upload", help="догрузить сохранённый CSV в таблицу")
    p.add_argument("--niche", help="ниша/запрос, например «стоматология»")
    p.add_argument("--limit", type=int, help="максимум мест на запрос")
    p.add_argument("--no-audit", action="store_true", help="не проверять существующие сайты (как в v1)")
    args = p.parse_args(argv)
    if args.city and not args.niche:
        p.error("--city требует --niche")
    return args


def load_jobs(args: argparse.Namespace, settings: Settings) -> list[Job]:
    default = args.limit if args.limit is not None else settings.default_limit
    if args.city:
        jobs = [Job(args.city, args.niche, default)]
    else:
        jobs = _batch_jobs(Path(args.batch), default)
    if any(j.limit <= 0 for j in jobs):
        raise ConfigError("limit должен быть больше 0")
    return jobs


def _batch_jobs(path: Path, default: int) -> list[Job]:
    hint = f"{path}: ожидается список вида «- city: Алматы / niches: [стоматология, кафе] / limit: 100»"
    try:
        entries = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise ConfigError(f"{path}: {e}") from None
    if not isinstance(entries, list) or not entries:
        raise ConfigError(hint)
    jobs = []
    for e in entries:
        niches = e.get("niches") if isinstance(e, dict) else None
        if not (isinstance(e, dict) and isinstance(e.get("city"), str) and isinstance(niches, list) and niches
                and all(isinstance(n, str) and n.strip() for n in niches)):
            raise ConfigError(hint)
        limit = e.get("limit", default)
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise ConfigError(f"{path}: limit должен быть целым числом")
        jobs += [Job(e["city"], n, limit) for n in niches]
    return jobs


def check_budget(jobs: list[Job], settings: Settings) -> str:
    total = sum(j.limit for j in jobs)
    if total > settings.max_places_per_run:
        raise ConfigError(f"Лимит {total} мест больше MAX_PLACES_PER_RUN={settings.max_places_per_run}")
    return f"Запрос до {total} мест ≈ ${total / 1000 * settings.price_per_1000:.2f}"


def process(
    raw_items: list[dict[str, Any]], niche: str, rules: Rules, today: date, summary: Summary,
    fetch: Fetch | None = None,
) -> list[list[Any]]:
    """fetch=None — без проверки сайтов: настоящий сайт = «Сайт есть», как в v1."""
    summary.found += len(raw_items)
    leads = []
    for raw in raw_items:
        try:
            lead = normalize(raw)
        except Exception as e:  # одна странная карточка не должна валить весь прогон
            logging.warning("Пропущена битая карточка %s: %s", raw.get("placeId"), e)
            lead = None
        if lead:
            leads.append(lead)
    summary.broken += len(raw_items) - len(leads)
    branches = branch_counts(leads)
    quals = [qualify(lead, branches, rules) for lead in leads]
    if fetch is not None:
        urls = [u for lead, q in zip(leads, quals) if q.site_type == "real" for u in real_urls(lead, rules)]
        if urls:
            print(f"Проверяю сайты: {len(set(urls))}…")
            try:
                audit = audit_sites(urls, rules.audit, today.year, fetch)
            except Exception as e:  # сбой проверки не должен терять оплаченные карточки
                print(f"Проверка сайтов не удалась: {e}. Сайты помечены «не проверен»")
                audit = AuditRun()
            summary.interrupted = summary.interrupted or audit.interrupted
            quals = [apply_audit(q, lead, audit.results, rules) for lead, q in zip(leads, quals)]
    rows = []
    for lead, q in zip(leads, quals):
        if q.is_lead:
            summary.leads += 1
            if q.site_type == "bad_site":
                summary.bad_site += 1
            rows.append(to_row(lead, q, score(lead, q, rules), niche, today))
        elif q.site_type == "chain":
            summary.chains += 1
        elif q.site_type == "unchecked":
            summary.unchecked += 1
        else:
            summary.real_site += 1
    return rows


def _write(rows: list[list[Any]], settings: Settings, worksheet: Any, now: datetime, summary: Summary) -> int:
    if not rows:
        return 0
    try:
        ws = worksheet if worksheet is not None else open_worksheet(settings)
        result = append_leads(ws, rows)
    except Exception as e:  # любой сбой Google не должен терять оплаченные данные
        path = save_csv(rows, Path("out"), now)
        print(f"Таблица недоступна: {e}. Лиды сохранены в {path}. Догрузить: python run.py --upload {path}")
        return 1
    summary.added += result.added
    summary.duplicates += result.duplicates
    return 0


def main(
    argv: list[str] | None = None,
    *,
    client: Any = None,
    worksheet: Any = None,
    today: date | None = None,
    now: datetime | None = None,
    fetch: Fetch | None = None,
) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    now = now or datetime.now()
    today = today or now.date()
    summary = Summary()
    try:
        settings = load_settings()
        if worksheet is None:
            settings.require("sheet_id")

        if args.upload:
            code = _write(read_csv(Path(args.upload)), settings, worksheet, now, summary)
            print(f"Догружено: новых в таблице {summary.added}, дублей {summary.duplicates}")
            return code

        settings.require("apify_token")
        jobs = load_jobs(args, settings)
        print(check_budget(jobs, settings))
        rules = load_rules()
        if args.no_audit:
            fetch = None
        else:
            fetch = fetch or partial(http_fetch, timeout=rules.audit.timeout)
        if client is None:
            from apify_client import ApifyClient

            client = ApifyClient(settings.apify_token)
    except ConfigError as e:
        print(f"Ошибка настройки: {e}")
        return 1

    rows: list[list[Any]] = []
    failed = False
    try:
        for job in jobs:
            print(f"→ {job.city} / {job.niche} (до {job.limit})")
            try:
                items = fetch_places(client, settings.actor_id, job.city, job.niche, job.limit)
                rows += process(items, job.niche, rules, today, summary, fetch)
            except SourceError as e:
                print(f"Ошибка источника: {e}")
                failed = True
            except Exception as e:  # неожиданная ошибка в одном задании не должна терять оплаченные
                print(f"Ошибка в задании {job.city} / {job.niche}: {e}")
                failed = True
            if summary.interrupted:
                print("Прервано — сохраняю то, что уже собрано")
                failed = True
                break
    finally:  # даже при Ctrl-C сохраняем то, что уже собрано
        code = _write(rows, settings, worksheet, now, summary)
        print(summary.format())
    return 1 if failed or code else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.exit(main())
