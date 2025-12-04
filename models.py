from sqlalchemy import Column, Integer, String, Numeric, Date, Boolean
from sqlalchemy.ext.declarative import declarative_base
 
Base = declarative_base()
 
class Receipt(Base):
    __tablename__ = "receipts"
 
    id = Column(Integer, primary_key=True, index=True)
    merchant = Column(String(255))
    receipt_date = Column(Date, nullable=True)
    total = Column(Numeric(10, 2))
    category = Column(String(255))
    payment_method = Column(String(255))
    is_duplicate = Column(Boolean, default=False)
    fraud_flags = Column(String(500))
    unique_key = Column(String(255), unique=True)
    duplicate_of = Column(Integer, nullable=True)
    status = Column(String(50), default="Pending")
    admin_comment = Column(String(500), nullable=True)
    gst_number = Column(String(50), nullable=True)