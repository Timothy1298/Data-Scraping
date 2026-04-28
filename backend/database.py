"""
backend/database.py
-------------------
Database models and session management for the Kenya Political Intelligence Platform.
"""

from datetime import datetime
from typing import Optional

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text, create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker

# Database URL - adjust for your setup
DATABASE_URL = "sqlite:///./scraped_posts.db"  # For development/testing

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {},
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


class ScrapedPost(Base):
    """
    Model for scraped posts/articles from various sources.
    """
    __tablename__ = "scraped_posts"

    id = Column(Integer, primary_key=True, index=True)
    source = Column(String(50), index=True)  # e.g., "nation", "standard"
    source_type = Column(String(20), index=True)  # e.g., "news_site", "twitter"
    text = Column(Text, nullable=False)
    url = Column(String(500), nullable=False, unique=True)
    scraped_at = Column(DateTime, default=datetime.utcnow)
    published_at = Column(DateTime, nullable=True)
    language = Column(String(5), default="en")
    content_hash = Column(String(64), unique=True, index=True)  # MD5 hash
    is_processed = Column(Boolean, default=False)


# Create tables
Base.metadata.create_all(bind=engine)


def get_db():
    """Dependency for getting database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
