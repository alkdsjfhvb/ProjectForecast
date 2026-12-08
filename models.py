from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel
from passlib.context import CryptContext
from database import engine, User, Transactions
from forecast import forecast
import yfinance as yf

class UserCreate(BaseModel):
    username: str
    Name: str
    email: str
    password: str
#so the UserCreate is temporary and is just for storing the information temporary before adding it to the actual db

class UserLogin(BaseModel):
    username: str
    password: str

# the same  applies to userlogin

class TradeRequest(BaseModel):
    username: str
    share_code: str
    amount: float  # Number of shares (e.g., 5.0)
    action: str  # Either "BUY" or "SELL"

# and for TradeRequest(it uses data temporary before actuallt saving it to the databse)

