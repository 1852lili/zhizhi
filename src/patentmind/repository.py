from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from .models import (
    Classification,
    Organization,
    Patent,
    PatentClassification,
    PatentConcept,
    PatentOrganization,
    TechnologyConcept,
)


@dataclass
class SearchResult:
    patent: Patent
    score: float
    matched_fields: list[str]


PATENT_OPTIONS = (
    selectinload(Patent.organizations).selectinload(PatentOrganization.organization),
    selectinload(Patent.inventors),
    selectinload(Patent.classifications).selectinload(PatentClassification.classification),
    selectinload(Patent.concepts).selectinload(PatentConcept.concept),
    selectinload(Patent.outgoing_citations),
    selectinload(Patent.incoming_citations),
)


def list_patents(session: Session, limit: int = 1000) -> list[Patent]:
    statement = select(Patent).options(*PATENT_OPTIONS)
    return list(session.scalars(statement.limit(limit)).unique())


def get_patent(session: Session, patent_id: int) -> Patent | None:
    return session.scalar(select(Patent).options(*PATENT_OPTIONS).where(Patent.id == patent_id))


def search_patents(
    session: Session,
    query: str = "",
    applicant: str = "",
    ipc: str = "",
    concept_key: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 100,
) -> list[SearchResult]:
    statement = select(Patent).options(*PATENT_OPTIONS)
    if applicant:
        statement = statement.join(PatentOrganization).join(Organization).where(
            Organization.name.ilike(f"%{applicant}%")
        )
    if ipc:
        statement = statement.join(PatentClassification).join(Classification).where(
            Classification.code.ilike(f"%{ipc}%")
        )
    if concept_key:
        statement = statement.join(PatentConcept).join(TechnologyConcept).where(
            TechnologyConcept.key == concept_key
        )
    if year_from:
        statement = statement.where(func.extract("year", Patent.publication_date) >= year_from)
    if year_to:
        statement = statement.where(func.extract("year", Patent.publication_date) <= year_to)
    if query.strip():
        tokens = [token for token in re.split(r"\s+", query.strip()) if token]
        clauses = []
        for token in tokens:
            clauses.extend((Patent.title.ilike(f"%{token}%"), Patent.abstract.ilike(f"%{token}%")))
        statement = statement.where(or_(*clauses))
    patents = list(session.scalars(statement.limit(max(limit * 5, 200))).unique())
    tokens = [token.lower() for token in re.split(r"\s+", query.strip()) if token]
    results: list[SearchResult] = []
    for patent in patents:
        title = patent.title.lower()
        abstract = patent.abstract.lower()
        claims = patent.claims.lower()
        score = 0.0
        fields: list[str] = []
        for token in tokens:
            if token in title:
                score += 5
                fields.append("标题")
            if token in abstract:
                score += 2
                fields.append("摘要")
            if token in claims:
                score += 1
                fields.append("权利要求")
        if not tokens:
            score = 1.0
        results.append(SearchResult(patent=patent, score=score, matched_fields=sorted(set(fields))))
    return sorted(
        results,
        key=lambda item: (item.score, item.patent.publication_date or item.patent.application_date),
        reverse=True,
    )[:limit]


def summary_counts(session: Session) -> dict[str, int]:
    return {
        "patents": session.scalar(select(func.count(Patent.id))) or 0,
        "organizations": session.scalar(select(func.count(Organization.id))) or 0,
        "concepts": session.scalar(select(func.count(TechnologyConcept.id))) or 0,
    }

