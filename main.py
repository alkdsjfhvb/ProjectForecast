from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel
from passlib.context import CryptContext
from database import engine, User, Transactions, Holding, Base
from forecast import forecast
import yfinance as yf
from models import UserCreate, UserLogin, TradeRequest



from fastapi.responses import FileResponse
import shutil

import uvicorn

app = FastAPI()


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()






import html
from fastapi.responses import HTMLResponse

def _render_table(title: str, rows: list[dict]) -> str:
    if not rows:
        return f"<h3>{html.escape(title)} (0 rows)</h3><p>Empty</p>"
    headers = list(rows[0].keys())
    th = "".join(f"<th>{html.escape(str(h))}</th>" for h in headers)
    trs = []
    for r in rows:
        tds = "".join(f"<td>{html.escape(str(r.get(h, '')))}</td>" for h in headers)
        trs.append(f"<tr>{tds}</tr>")
    return (
        f"<h3>{html.escape(title)} ({len(rows)} rows)</h3>"
        f"<table border='1' cellpadding='6' cellspacing='0'><thead><tr>{th}</tr></thead>"
        f"<tbody>{''.join(trs)}</tbody></table>"
    )


@app.get("/export-csv/preview", response_class=HTMLResponse)
def export_csv_preview(db: Session = Depends(get_db)):


    users = [
        {
            "id": u.id,
            "username": u.username,
            "email": u.email,
            "cash_balance": u.cash_balance,
        }
        for u in db.query(User).all()
    ]
    holdings = [
        {
            "id": h.id,
            "user_id": h.user_id,
            "share_code": h.share_code,
            "amount": h.amount,
        }
        for h in db.query(Holding).all()
    ]
    txs = [
        {
            "id": t.id,
            "user_id": t.user_id,
            "share_code": t.share_code,
            "amount": t.amount,
            "purchase_price": t.purchase_price,
            "timestamp": t.timestamp,
        }
        for t in db.query(Transactions).order_by(Transactions.id.desc()).limit(50).all()
    ]

    body = (
        "<h2>Database Snapshot</h2>"
        + _render_table("users", users)
        + _render_table("holdings", holdings)
        + _render_table("transactions (latest 50)", txs)
    )
    return f"<html><body style='font-family:sans-serif'>{body}</body></html>"










# ==================== API ENDPOINTS ====================

@app.get("/")
def read_root():
    return {"message": "Market Forecast API is running!"}


#----------------- registration

@app.post("/register")
def register_user(user: UserCreate, db: Session = Depends(get_db)):
    # Check if user already exists
    existing_user = db.query(User).filter(User.username == user.username).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Username already taken")

    hashed_password = pwd_context.hash(user.password)

    new_user = User(
        username=user.username,
        Name=user.Name,
        email=user.email,
        password_hash=hashed_password
    )

    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    return {"message": "User registered successfully!", "username": new_user.username}



#--------------- forecast
@app.get("/forecast/{ticker}")
def get_stock_forecast(ticker: str):
    try:
        result = forecast(ticker)
        return result.tolist()

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))



#--------------- login

@app.post("/login")
def login_user(user: UserLogin, db: Session = Depends(get_db)):
    #search
    db_user = db.query(User).filter(User.email == user.email).first()
    if not db_user:
        raise HTTPException(status_code=400, detail="Incorrect email or password")

  # check pass
    is_password_valid = pwd_context.verify(user.password, db_user.password_hash)
    if not is_password_valid:
        raise HTTPException(status_code=400, detail="Incorrect email or password")

    # return the info
    return {
        "message": "Login successful!",
        "username": db_user.username,
        "name": db_user.Name,
        "cash_balance": db_user.cash_balance
    }



#----------see portfolio

@app.get("/portfolio/{username}")
def get_user_portfolio(username: str, db: Session = Depends(get_db)):

    db_user = db.query(User).filter(User.username == username).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")

    user_holdings = (
        db.query(Holding)
        .filter(Holding.user_id == db_user.id, Holding.amount > 0)
        .all()
    )
    holdings_list = [
        {"share_code": h.share_code, "amount": h.amount}
        for h in user_holdings
    ]

    #find all the transactions of this user
    user_transactions = db.query(Transactions).filter(Transactions.user_id == db_user.id).all()


    transactions_list = [
        {
            "id": tx.id,
            "share_code": tx.share_code,
            "amount": tx.amount,
            "purchase_price": tx.purchase_price,
            "timestamp": tx.timestamp
        }
        for tx in user_transactions
    ]


    return {
        "username": db_user.username,
        "name": db_user.Name,
        "email": db_user.email,
        "cash_balance": db_user.cash_balance,
        "holdings": holdings_list,
        "transactions": transactions_list
    }


#------- see price; buy and sell


@app.post("/trade")
def execute_trade(trade: TradeRequest, db: Session = Depends(get_db)):

    db_user = db.query(User).filter(User.username == trade.username).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="User not found")

    symbol = trade.share_code.upper()

    # live price
    try:
        ticker_obj = yf.Ticker(symbol)
        todays_data = ticker_obj.history(period="1d")
        if todays_data.empty:
            raise ValueError(f"No market data found for ticker: {symbol}")
        current_price = float(todays_data['Close'].iloc[-1])
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not fetch price for {symbol}: {str(e)}")

    total_cost = trade.amount * current_price
    action = trade.action.upper()

    holding = (
        db.query(Holding)
        .filter(Holding.user_id == db_user.id, Holding.share_code == symbol)
        .first()
    )



    if action == "BUY":
        # Check if the user has enough money

        #no
        if db_user.cash_balance < total_cost:
            raise HTTPException(status_code=400, detail="Insufficient cash balance for this trade")

        #yes
        db_user.cash_balance -= total_cost
        stored_amount = trade.amount  # Positive amount indicates shares owned
        if holding is None:
            holding = Holding(user_id=db_user.id, share_code=symbol, amount=trade.amount)
            db.add(holding)
        else:
            holding.amount += trade.amount



    elif action == "SELL":
        # Add cash back
        if holding is None or holding.amount < trade.amount:
            raise HTTPException(status_code=400, detail="Insufficient shares to sell")
        db_user.cash_balance += total_cost
        stored_amount = -trade.amount  # Negative amount indicates shares sold/removed
        holding.amount -= trade.amount

    else:
        raise HTTPException(status_code=400, detail="Invalid action. Must be 'BUY' or 'SELL'.")

    #Save the transaction
    new_transaction = Transactions(
        user_id=db_user.id,
        share_code=symbol,
        amount=stored_amount,
        purchase_price=current_price
    )

    db.add(new_transaction)
    db.commit()
    db.refresh(db_user)

    return {
        "message": f"Successfully executed {action} order for {trade.amount} shares of {symbol}",
        "execution_price": current_price,
        "total_amount": total_cost,
        "new_cash_balance": db_user.cash_balance,
        "stock_amount": holding.amount
    }
if __name__ == "__main__":

    uvicorn.run(app, host="0.0.0.0", port=8001)
