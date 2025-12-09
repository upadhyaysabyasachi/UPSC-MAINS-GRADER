"""
Supabase database client and connection management.
"""
import os
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv()

# Supabase configuration
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

# Initialize Supabase client
supabase: Client | None = None
supabase_admin: Client | None = None

if SUPABASE_URL and SUPABASE_KEY:
    try:
        supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
        print("Supabase client initialized")
    except Exception as e:
        print(f"Warning: Failed to initialize Supabase client: {e}")

if SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY:
    try:
        supabase_admin = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
        print("Supabase admin client initialized")
    except Exception as e:
        print(f"Warning: Failed to initialize Supabase admin client: {e}")

def get_supabase() -> Client:
    """Get the Supabase client instance."""
    if not supabase:
        raise Exception("Supabase client not initialized. Check SUPABASE_URL and SUPABASE_KEY in .env")
    return supabase

def get_supabase_admin() -> Client:
    """Get the Supabase admin client instance (for service role operations)."""
    if not supabase_admin:
        raise Exception("Supabase admin client not initialized. Check SUPABASE_SERVICE_ROLE_KEY in .env")
    return supabase_admin

