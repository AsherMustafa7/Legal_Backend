"""SQLAlchemy ORM models for Indian legal cases and clustering benchmarks."""
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, Float, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.database import Base


class LegalCase(Base):
    __tablename__ = "legal_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_name: Mapped[str] = mapped_column(String(255), index=True)
    source_corpus: Mapped[str] = mapped_column(String(32), index=True, default="uploaded")
    court_level: Mapped[str] = mapped_column(String(32), index=True, default="High Court")
    court_name: Mapped[Optional[str]] = mapped_column(String(200), index=True, nullable=True)

    case_title: Mapped[Optional[str]] = mapped_column(String(400), nullable=True)
    petitioner: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    respondent: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    judgment_date: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    judgment_year: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)

    state: Mapped[Optional[str]] = mapped_column(String(80), index=True, nullable=True)
    district: Mapped[Optional[str]] = mapped_column(String(120), index=True, nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    location_raw: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    location_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    location_method: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    location_context: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    latitude: Mapped[Optional[float]] = mapped_column(Float, index=True, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, index=True, nullable=True)
    geo_precision: Mapped[str] = mapped_column(String(24), default="none")

    primary_crime_label: Mapped[str] = mapped_column(String(80), index=True, default="unlabeled")
    crime_labels_json: Mapped[str] = mapped_column(Text, default="[]")
    ipc_sections_json: Mapped[str] = mapped_column(Text, default="[]")
    acts_json: Mapped[str] = mapped_column(Text, default="[]")
    keywords_json: Mapped[str] = mapped_column(Text, default="[]")
    entities_json: Mapped[str] = mapped_column(Text, default="{}")
    extraction_tiers_json: Mapped[str] = mapped_column(Text, default="[]")

    cluster_kmeans: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    cluster_gmm: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    cluster_lda: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    cluster_dbscan: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    consensus_label: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)

    # 3-Layer Deduplication & Batch Audit Columns
    file_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    content_fingerprint: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    legal_key: Mapped[Optional[str]] = mapped_column(String(255), index=True, nullable=True)
    batch_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)

    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )

    __table_args__ = (
        Index("ix_cases_court_crime_state", "court_level", "primary_crime_label", "state"),
        Index("ix_cases_year_crime", "judgment_year", "primary_crime_label"),
        Index("ix_cases_lat_lon", "latitude", "longitude"),
    )


class IngestionBatch(Base):
    __tablename__ = "ingestion_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_name: Mapped[str] = mapped_column(String(255))
    total_scanned: Mapped[int] = mapped_column(Integer, default=0)
    inserted_count: Mapped[int] = mapped_column(Integer, default=0)
    enriched_count: Mapped[int] = mapped_column(Integer, default=0)
    duplicates_skipped: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="completed")  # completed | rolled_back
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class SystemState(Base):
    __tablename__ = "system_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_int: Mapped[int] = mapped_column(Integer, default=0)
    value_text: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )


class ClusteringRun(Base):
    __tablename__ = "clustering_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    corpus_scope: Mapped[str] = mapped_column(String(32), index=True)  # supreme_court | high_court | combined
    algorithm: Mapped[str] = mapped_column(String(48), index=True)
    num_cases: Mapped[int] = mapped_column(Integer, default=0)
    num_clusters: Mapped[int] = mapped_column(Integer, default=0)
    silhouette_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    calinski_harabasz: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    davies_bouldin: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    label_coverage_pct: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    label_distribution_json: Mapped[str] = mapped_column(Text, default="{}")
    pairwise_metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    top_terms_json: Mapped[str] = mapped_column(Text, default="{}")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc)
    )
