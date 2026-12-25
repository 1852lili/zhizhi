from __future__ import annotations

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Organization, Patent, PatentConcept, PatentOrganization, TechnologyConcept


def yearly_counts(session: Session) -> pd.DataFrame:
    year = func.extract("year", Patent.publication_date).label("year")
    statement = select(year, func.count(Patent.id).label("count")).where(
        Patent.publication_date.is_not(None)
    )
    rows = session.execute(statement.group_by(year).order_by(year)).all()
    return pd.DataFrame(rows, columns=["year", "count"])


def top_applicants(session: Session, limit: int = 12) -> pd.DataFrame:
    statement = (
        select(Organization.name, func.count(PatentOrganization.patent_id).label("count"))
        .join(PatentOrganization, Organization.id == PatentOrganization.organization_id)
        .join(Patent, Patent.id == PatentOrganization.patent_id)
    )
    rows = session.execute(
        statement.group_by(Organization.name)
        .order_by(func.count(PatentOrganization.patent_id).desc())
        .limit(limit)
    ).all()
    return pd.DataFrame(rows, columns=["applicant", "count"])


def concept_counts(session: Session) -> pd.DataFrame:
    statement = (
        select(TechnologyConcept.name, TechnologyConcept.key, func.count(PatentConcept.patent_id))
        .join(PatentConcept, TechnologyConcept.id == PatentConcept.concept_id)
        .join(Patent, Patent.id == PatentConcept.patent_id)
    )
    rows = session.execute(
        statement.group_by(TechnologyConcept.name, TechnologyConcept.key)
        .order_by(func.count(PatentConcept.patent_id).desc())
    ).all()
    return pd.DataFrame(rows, columns=["concept", "key", "count"])

