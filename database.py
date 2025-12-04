import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base
from dotenv import load_dotenv
 
load_dotenv()
 
DB_SERVER = os.getenv("DB_SERVER")
DB_NAME = os.getenv("DB_NAME")
ODBC_DRIVER = os.getenv("ODBC_DRIVER")
 
DATABASE_URL = (
    f"mssql+pyodbc://@{DB_SERVER}/{DB_NAME}?"
    f"driver={ODBC_DRIVER.replace(' ', '+')}&Trusted_Connection=yes"
)
 
engine = create_engine(DATABASE_URL, fast_executemany=True)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
Base = declarative_base()