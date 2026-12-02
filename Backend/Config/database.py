from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv
import os

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

DATABASE_URI = os.getenv("DATABASE_URI") or os.getenv("DATABASE_URL")

SQL_ALCHEMY_DATABASE_URL = DATABASE_URI



def get_db():
    db = sessionLocal()
    try: 
        yield db
    finally:
        db.close()


engine = create_engine(SQL_ALCHEMY_DATABASE_URL)

sessionLocal = sessionmaker(autocommit=False,autoflush=False,bind=engine)

Base = declarative_base()