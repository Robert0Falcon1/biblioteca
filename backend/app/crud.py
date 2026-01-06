from sqlalchemy.orm import Session
from sqlalchemy import and_, or_, select, update
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional, List
from . import models, schemas
from .config import settings
from .security import hash_password, verify_password

# Book CRUD
def get_book(db: Session, book_id: int):
    return db.query(models.Book).filter(models.Book.id == book_id).first()

def get_book_by_isbn(db: Session, isbn: str):
    return db.query(models.Book).filter(models.Book.isbn == isbn).first()

def get_books(db: Session, skip: int = 0, limit: int = 100):
    return db.query(models.Book).offset(skip).limit(limit).all()

def search_books(db: Session, search_params: schemas.BookSearch):
    query = db.query(models.Book)
    
    if search_params.genre:
        query = query.filter(models.Book.genre.ilike(f"%{search_params.genre}%"))
    if search_params.author:
        query = query.filter(models.Book.author.ilike(f"%{search_params.author}%"))
    if search_params.title:
        query = query.filter(models.Book.title.ilike(f"%{search_params.title}%"))
    if search_params.available_only:
        query = query.filter(models.Book.available_copies > 0)
    
    return query.all()

def create_book(db: Session, book: schemas.BookCreate):
    db_book = models.Book(
        **book.model_dump(),
        available_copies=book.total_copies
    )
    db.add(db_book)
    db.commit()
    db.refresh(db_book)
    return db_book

# User CRUD
def get_user(db: Session, user_id: int):
    return db.query(models.User).filter(models.User.id == user_id).first()

def get_user_by_library_card(db: Session, library_card: str):
    return db.query(models.User).filter(models.User.library_card == library_card).first()

def get_user_by_email(db: Session, email: str):
    return db.query(models.User).filter(models.User.email == email).first()

def create_user(db: Session, user: schemas.UserCreate):
    data = user.model_dump()
    plain_password = data.pop("password")
    db_user = models.User(**data, password_hash=hash_password(plain_password))
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user


def authenticate_user(db: Session, library_card: str, password: str):
    user = get_user_by_library_card(db, library_card)
    if not user:
        return None
    if not user.password_hash or not verify_password(password, user.password_hash):
        return None
    return user

# Loan CRUD
def get_loan(db: Session, loan_id: int):
    return db.query(models.Loan).filter(models.Loan.id == loan_id).first()

def get_user_loans(db: Session, user_id: int):
    _auto_update_overdue_status(db)
    return (
        db.query(models.Loan)
        .filter(models.Loan.user_id == user_id)
        .order_by(models.Loan.start_date.desc())
        .all()
    )


def _auto_update_overdue_status(db: Session) -> int:
    """Aggiorna automaticamente i prestiti scaduti.

    In questo modo la dashboard non dipende più da una chiamata manuale.
    """
    today = date.today()
    result = db.execute(
        update(models.Loan)
        .where(
            and_(
                models.Loan.status == "in_corso",
                models.Loan.expected_return_date < today,
            )
        )
        .values(status="in_ritardo")
    )
    db.commit()
    return int(getattr(result, "rowcount", 0) or 0)

def get_active_loans(db: Session):
    _auto_update_overdue_status(db)
    return db.query(models.Loan).filter(
        models.Loan.status.in_(["in_corso", "in_ritardo"])
    ).all()

def get_overdue_loans(db: Session):
    _auto_update_overdue_status(db)
    today = date.today()
    # "Overdue" = non restituito e scaduto (o già marcato in ritardo)
    return db.query(models.Loan).filter(
        and_(
            models.Loan.status.in_(["in_corso", "in_ritardo"]),
            models.Loan.expected_return_date < today,
        )
    ).all()

def count_active_user_loans(db: Session, user_id: int) -> int:
    return db.query(models.Loan).filter(
        and_(
            models.Loan.user_id == user_id,
            models.Loan.status.in_(["in_corso", "in_ritardo"])
        )
    ).count()

def create_loan(db: Session, loan: schemas.LoanCreate):
    _auto_update_overdue_status(db)

    # Check if user has reached max loans
    active_loans = count_active_user_loans(db, loan.user_id)
    if active_loans >= settings.MAX_LOANS_PER_USER:
        raise ValueError(f"Hai raggiunto il limite di {settings.MAX_LOANS_PER_USER} prestiti simultanei. Restituisci un libro prima di prenotarne altri.")
    
    # Concorrenza: blocca la riga del libro (SELECT ... FOR UPDATE)
    try:
        with db.begin():
            book = (
                db.query(models.Book)
                .filter(models.Book.id == loan.book_id)
                .with_for_update()
                .first()
            )
            if not book or book.available_copies <= 0:
                raise ValueError("Libro non disponibile")

            start = date.today()
            expected = start + timedelta(days=settings.DEFAULT_LOAN_DAYS)

            db_loan = models.Loan(
                user_id=loan.user_id,
                book_id=loan.book_id,
                start_date=start,
                expected_return_date=expected,
                status="in_corso",
            )

            book.available_copies -= 1
            db.add(db_loan)

        # Dopo il commit (automatico) ricarica
        db.refresh(db_loan)
        return db_loan
    except ValueError:
        # Le ValueError vanno propagate così come sono
        raise
    except Exception as e:
        db.rollback()
        raise

def return_loan(db: Session, loan_id: int, return_date: date):
    _auto_update_overdue_status(db)

    try:
        with db.begin():
            # Blocca il prestito per evitare doppie restituzioni concorrenti
            loan = (
                db.query(models.Loan)
                .filter(models.Loan.id == loan_id)
                .with_for_update()
                .first()
            )
            if not loan:
                raise ValueError("Prestito non trovato")
            if loan.status == "restituito":
                raise ValueError("Libro già restituito")

            # Calcolo penale
            penalty = Decimal("0.0")
            if return_date > loan.expected_return_date:
                days_late = (return_date - loan.expected_return_date).days
                penalty = Decimal(str(days_late * settings.PENALTY_PER_DAY))

            loan.actual_return_date = return_date
            loan.status = "restituito"
            loan.penalty_amount = penalty

            # Aggiorna disponibilità libro (lock)
            book = (
                db.query(models.Book)
                .filter(models.Book.id == loan.book_id)
                .with_for_update()
                .first()
            )
            if book:
                book.available_copies += 1

        db.refresh(loan)
        return loan
    except ValueError:
        raise
    except Exception:
        db.rollback()
        raise

def update_overdue_status(db: Session):
    """Manteniamo l'endpoint per compatibilità, ma non è più necessario chiamarlo manualmente."""
    return _auto_update_overdue_status(db)