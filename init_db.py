from database import Base, engine
from models import Receipt

# Drop all tables and recreate
Base.metadata.drop_all(bind=engine)
Base.metadata.create_all(bind=engine)

print("Database initialized successfully!")
