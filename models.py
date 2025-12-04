from sqlalchemy import Column, Integer, String, Float, Date, Boolean
from sqlalchemy.ext.declarative import declarative_base
 
Base = declarative_base()
 
class Receipt(Base):
    __tablename__ = "receipts"
 
    id = Column(Integer, primary_key=True, index=True)
    merchant = Column(String)
    gst_number = Column(String)
    receipt_date = Column(Date, nullable=True)
    total = Column(Float)
    category = Column(String)
    payment_method = Column(String)
    is_duplicate = Column(Integer, default=0)
    fraud_flags = Column(String)
    unique_key = Column(String, unique=True)
 
    duplicate_of = Column(Integer, nullable=True)
    status = Column(String, default="Pending")
    admin_comment = Column(String, nullable=True)