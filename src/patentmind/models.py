from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Patent(Base):
    __tablename__ = "patents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    publication_number: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    title: Mapped[str] = mapped_column(String(500), index=True)
    abstract: Mapped[str] = mapped_column(Text, default="")
    claims: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    application_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    publication_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    legal_status: Mapped[str] = mapped_column(String(120), default="未知", index=True)
    family_id: Mapped[str] = mapped_column(String(120), default="", index=True)
    source_url: Mapped[str] = mapped_column(Text, default="")
    fulltext_file: Mapped[str] = mapped_column(String(300), default="")
    source_type: Mapped[str] = mapped_column(String(80), default="unknown")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    organizations: Mapped[list[PatentOrganization]] = relationship(
        back_populates="patent", cascade="all, delete-orphan"
    )
    inventors: Mapped[list[PatentInventor]] = relationship(
        back_populates="patent", cascade="all, delete-orphan"
    )
    classifications: Mapped[list[PatentClassification]] = relationship(
        back_populates="patent", cascade="all, delete-orphan"
    )
    concepts: Mapped[list[PatentConcept]] = relationship(
        back_populates="patent", cascade="all, delete-orphan"
    )
    outgoing_citations: Mapped[list[PatentCitation]] = relationship(
        foreign_keys="PatentCitation.citing_patent_id",
        back_populates="citing_patent",
        cascade="all, delete-orphan",
    )
    incoming_citations: Mapped[list[PatentCitation]] = relationship(
        foreign_keys="PatentCitation.cited_patent_id", back_populates="cited_patent"
    )


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    normalized_name: Mapped[str] = mapped_column(String(300), unique=True, index=True)
    patents: Mapped[list[PatentOrganization]] = relationship(back_populates="organization")


class Inventor(Base):
    __tablename__ = "inventors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    normalized_name: Mapped[str] = mapped_column(String(200), index=True)
    patents: Mapped[list[PatentInventor]] = relationship(back_populates="inventor")
    __table_args__ = (UniqueConstraint("name", "normalized_name", name="uq_inventor_identity"),)


class Classification(Base):
    __tablename__ = "classifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    system: Mapped[str] = mapped_column(String(20), default="IPC")
    patents: Mapped[list[PatentClassification]] = relationship(back_populates="classification")


class TechnologyConcept(Base):
    __tablename__ = "technology_concepts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    parent_key: Mapped[str] = mapped_column(String(100), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    patents: Mapped[list[PatentConcept]] = relationship(back_populates="concept")


class PatentOrganization(Base):
    __tablename__ = "patent_organizations"

    patent_id: Mapped[int] = mapped_column(ForeignKey("patents.id", ondelete="CASCADE"), primary_key=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(40), default="applicant")
    patent: Mapped[Patent] = relationship(back_populates="organizations")
    organization: Mapped[Organization] = relationship(back_populates="patents")


class PatentInventor(Base):
    __tablename__ = "patent_inventors"

    patent_id: Mapped[int] = mapped_column(ForeignKey("patents.id", ondelete="CASCADE"), primary_key=True)
    inventor_id: Mapped[int] = mapped_column(ForeignKey("inventors.id", ondelete="CASCADE"), primary_key=True)
    patent: Mapped[Patent] = relationship(back_populates="inventors")
    inventor: Mapped[Inventor] = relationship(back_populates="patents")


class PatentClassification(Base):
    __tablename__ = "patent_classifications"

    patent_id: Mapped[int] = mapped_column(ForeignKey("patents.id", ondelete="CASCADE"), primary_key=True)
    classification_id: Mapped[int] = mapped_column(
        ForeignKey("classifications.id", ondelete="CASCADE"), primary_key=True
    )
    patent: Mapped[Patent] = relationship(back_populates="classifications")
    classification: Mapped[Classification] = relationship(back_populates="patents")


class PatentConcept(Base):
    __tablename__ = "patent_concepts"

    patent_id: Mapped[int] = mapped_column(ForeignKey("patents.id", ondelete="CASCADE"), primary_key=True)
    concept_id: Mapped[int] = mapped_column(
        ForeignKey("technology_concepts.id", ondelete="CASCADE"), primary_key=True
    )
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    evidence: Mapped[str] = mapped_column(Text, default="")
    extraction_method: Mapped[str] = mapped_column(String(50), default="dictionary")
    confirmed: Mapped[bool] = mapped_column(default=False)
    patent: Mapped[Patent] = relationship(back_populates="concepts")
    concept: Mapped[TechnologyConcept] = relationship(back_populates="patents")


class PatentCitation(Base):
    __tablename__ = "patent_citations"

    citing_patent_id: Mapped[int] = mapped_column(
        ForeignKey("patents.id", ondelete="CASCADE"), primary_key=True
    )
    cited_patent_id: Mapped[int] = mapped_column(
        ForeignKey("patents.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(String(80), default="import")
    citing_patent: Mapped[Patent] = relationship(
        foreign_keys=[citing_patent_id], back_populates="outgoing_citations"
    )
    cited_patent: Mapped[Patent] = relationship(
        foreign_keys=[cited_patent_id], back_populates="incoming_citations"
    )


class ImportRun(Base):
    __tablename__ = "import_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(300))
    source_type: Mapped[str] = mapped_column(String(80), default="csv")
    imported_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
