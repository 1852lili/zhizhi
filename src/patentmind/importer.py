from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import (
    Classification,
    ImportRun,
    Inventor,
    Organization,
    Patent,
    PatentCitation,
    PatentClassification,
    PatentConcept,
    PatentInventor,
    PatentOrganization,
    TechnologyConcept,
)
from .ontology import extract_concepts

REQUIRED_COLUMNS = {"publication_number", "title", "abstract"}


def normalize_name(value: str) -> str:
    return re.sub(r"[\s\-_,.，。()（）]+", "", (value or "").strip()).lower()


def split_values(value) -> list[str]:
    if value is None or pd.isna(value):
        return []
    return [part.strip() for part in str(value).split(";") if part.strip()]


def parse_date(value) -> date | None:
    if value is None or pd.isna(value) or str(value).strip() == "":
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(parsed) else parsed.date()


def read_csv(source: str | Path | bytes) -> pd.DataFrame:
    if isinstance(source, bytes):
        return pd.read_csv(io.BytesIO(source), dtype=str).fillna("")
    return pd.read_csv(source, dtype=str).fillna("")


def validate_dataframe(frame: pd.DataFrame) -> list[str]:
    missing = sorted(REQUIRED_COLUMNS - set(frame.columns))
    errors = [f"缺少必填字段：{', '.join(missing)}"] if missing else []
    if not missing:
        duplicates = frame[frame["publication_number"].duplicated()]["publication_number"].tolist()
        if duplicates:
            errors.append(f"文件内存在重复公开号：{', '.join(duplicates[:5])}")
        if frame["publication_number"].astype(str).str.strip().eq("").any():
            errors.append("存在空的 publication_number")
    return errors


def _get_or_create_org(session: Session, name: str) -> Organization:
    normalized = normalize_name(name)
    obj = session.scalar(select(Organization).where(Organization.normalized_name == normalized))
    if obj is None:
        obj = Organization(name=name.strip(), normalized_name=normalized)
        session.add(obj)
        session.flush()
    return obj


def _get_or_create_inventor(session: Session, name: str) -> Inventor:
    normalized = normalize_name(name)
    obj = session.scalar(
        select(Inventor).where(Inventor.name == name.strip(), Inventor.normalized_name == normalized)
    )
    if obj is None:
        obj = Inventor(name=name.strip(), normalized_name=normalized)
        session.add(obj)
        session.flush()
    return obj


def _get_or_create_classification(session: Session, code: str) -> Classification:
    obj = session.scalar(select(Classification).where(Classification.code == code.upper()))
    if obj is None:
        obj = Classification(code=code.upper(), system="IPC")
        session.add(obj)
        session.flush()
    return obj


def _get_or_create_concept(session: Session, match) -> TechnologyConcept:
    obj = session.scalar(select(TechnologyConcept).where(TechnologyConcept.key == match.key))
    if obj is None:
        obj = TechnologyConcept(
            key=match.key,
            name=match.name,
            parent_key=match.parent_key,
            description=match.description,
        )
        session.add(obj)
        session.flush()
    return obj


def import_dataframe(session: Session, frame: pd.DataFrame, filename: str = "upload.csv") -> ImportRun:
    errors = validate_dataframe(frame)
    if errors:
        raise ValueError("；".join(errors))

    run = ImportRun(filename=filename)
    session.add(run)
    session.flush()
    pending_citations: list[tuple[str, list[str]]] = []

    for _, row in frame.iterrows():
        number = row["publication_number"].strip()
        patent = session.scalar(select(Patent).where(Patent.publication_number == number))
        is_new = patent is None
        if patent is None:
            patent = Patent(publication_number=number, title="", abstract="")
            session.add(patent)
            session.flush()

        patent.title = row.get("title", "").strip()
        patent.abstract = row.get("abstract", "").strip()
        patent.claims = row.get("claims", "").strip()
        patent.description = row.get("description", "").strip()
        patent.application_date = parse_date(row.get("application_date"))
        patent.publication_date = parse_date(row.get("publication_date"))
        patent.legal_status = row.get("legal_status", "未知").strip() or "未知"
        patent.family_id = row.get("family_id", "").strip()
        patent.source_url = row.get("source_url", "").strip()
        patent.fulltext_file = row.get("fulltext_file", "").strip()
        patent.source_type = row.get("source_type", "csv").strip() or "csv"

        session.execute(delete(PatentOrganization).where(PatentOrganization.patent_id == patent.id))
        session.execute(delete(PatentInventor).where(PatentInventor.patent_id == patent.id))
        session.execute(delete(PatentClassification).where(PatentClassification.patent_id == patent.id))
        session.execute(delete(PatentConcept).where(PatentConcept.patent_id == patent.id))

        for name in split_values(row.get("applicants")):
            session.add(PatentOrganization(patent=patent, organization=_get_or_create_org(session, name)))
        for name in split_values(row.get("inventors")):
            session.add(PatentInventor(patent=patent, inventor=_get_or_create_inventor(session, name)))
        for code in split_values(row.get("ipc_codes")):
            session.add(
                PatentClassification(
                    patent=patent, classification=_get_or_create_classification(session, code)
                )
            )
        full_text = " ".join((patent.title, patent.abstract, patent.claims))
        for match in extract_concepts(full_text):
            session.add(
                PatentConcept(
                    patent=patent,
                    concept=_get_or_create_concept(session, match),
                    confidence=match.confidence,
                    evidence=match.evidence,
                    extraction_method="dictionary",
                )
            )
        pending_citations.append((number, split_values(row.get("citations"))))
        run.imported_count += int(is_new)
        run.updated_count += int(not is_new)

    session.flush()
    for citing_number, cited_numbers in pending_citations:
        citing = session.scalar(select(Patent).where(Patent.publication_number == citing_number))
        session.execute(delete(PatentCitation).where(PatentCitation.citing_patent_id == citing.id))
        for cited_number in cited_numbers:
            cited = session.scalar(select(Patent).where(Patent.publication_number == cited_number))
            if cited is not None and cited.id != citing.id:
                session.add(PatentCitation(citing_patent=citing, cited_patent=cited, source="csv"))
    return run


def import_csv(session: Session, source: str | Path | bytes, filename: str | None = None) -> ImportRun:
    frame = read_csv(source)
    if filename is None:
        filename = Path(source).name if isinstance(source, (str, Path)) else "upload.csv"
    return import_dataframe(session, frame, filename)
