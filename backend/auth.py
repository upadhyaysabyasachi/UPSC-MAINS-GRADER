"""
Authentication using Supabase Auth.
"""
from fastapi import HTTPException, Depends, Header
from typing import Optional
from supabase import Client
from database import get_supabase
import json

async def get_current_user(
    authorization: Optional[str] = Header(None),
    supabase: Client = Depends(get_supabase)
) -> dict:
    """
    Dependency to get the current authenticated user from Supabase session.
    Validates the access token and returns user information.
    """
    if not authorization:
        raise HTTPException(
            status_code=401,
            detail="Authorization header missing"
        )
    
    # Extract token from "Bearer <token>" format
    try:
        scheme, token = authorization.split()
        if scheme.lower() != "bearer":
            raise ValueError("Invalid authorization scheme")
    except ValueError:
        raise HTTPException(
            status_code=401,
            detail="Invalid authorization header format. Use 'Bearer <token>'"
        )
    
    try:
        # Verify the token and get user
        user_response = supabase.auth.get_user(token)
        
        if not user_response or not user_response.user:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired token"
            )
        
        return {
            "id": user_response.user.id,
            "email": user_response.user.email,
            "token": token
        }
    except Exception as e:
        print(f"Auth error: {e}")
        raise HTTPException(
            status_code=401,
            detail=f"Authentication failed: {str(e)}"
        )

async def register_user(email: str, password: str, supabase: Client = None) -> dict:
    """Register a new user with Supabase Auth."""
    if supabase is None:
        supabase = get_supabase()
    try:
        response = supabase.auth.sign_up({
            "email": email,
            "password": password
        })
        
        if not response.user:
            raise HTTPException(
                status_code=400,
                detail="Registration failed"
            )
        
        return {
            "user_id": response.user.id,
            "email": response.user.email,
            "message": "User registered successfully"
        }
    except Exception as e:
        print(f"Registration error: {e}")
        error_msg = str(e)
        if "already registered" in error_msg.lower() or "already exists" in error_msg.lower():
            raise HTTPException(
                status_code=400,
                detail="Email already registered"
            )
        raise HTTPException(
            status_code=400,
            detail=f"Registration failed: {error_msg}"
        )

async def login_user(email: str, password: str, supabase: Client = None) -> dict:
    """Login user with Supabase Auth and return session."""
    if supabase is None:
        supabase = get_supabase()
    try:
        response = supabase.auth.sign_in_with_password({
            "email": email,
            "password": password
        })
        
        if not response.user or not response.session:
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )
        
        return {
            "user_id": response.user.id,
            "email": response.user.email,
            "access_token": response.session.access_token,
            "refresh_token": response.session.refresh_token,
            "expires_at": response.session.expires_at
        }
    except Exception as e:
        print(f"Login error: {e}")
        error_msg = str(e)
        if "invalid" in error_msg.lower() or "wrong" in error_msg.lower():
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password"
            )
        raise HTTPException(
            status_code=401,
            detail=f"Login failed: {error_msg}"
        )

async def logout_user(token: str, supabase: Client = None) -> dict:
    """Logout user by invalidating the session."""
    if supabase is None:
        supabase = get_supabase()
    try:
        # Set the session for the client
        supabase.auth.set_session(token, "")
        # Sign out
        supabase.auth.sign_out()
        return {"message": "Logged out successfully"}
    except Exception as e:
        print(f"Logout error: {e}")
        # Even if there's an error, consider it successful
        return {"message": "Logged out"}

