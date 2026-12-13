"""Mock Customer API for the AFG MCP scenario. Read-only, in-memory data. Every /customers route requires a
Microsoft Entra ID access token validated in code (see auth.py); /healthz is anonymous for platform probes."""

import logging
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from pydantic import BaseModel

from .auth import AuthSettings, EntraTokenValidator

logger = logging.getLogger("customer-api")


class Customer(BaseModel):
    customerId: str
    name: str
    email: str
    phone: str
    city: str
    country: str
    loyaltyTier: str
    loyaltyPoints: int
    accountStatus: str
    memberSince: str


CUSTOMERS = {c.customerId: c for c in [
    Customer(customerId="C1001", name="Aisha Rahman", email="aisha.rahman@example.com", phone="+971-50-555-0101",
             city="Abu Dhabi", country="AE", loyaltyTier="Platinum", loyaltyPoints=182400,
             accountStatus="Active", memberSince="2016-04-11"),
    Customer(customerId="C1002", name="James Carter", email="james.carter@example.com", phone="+44-20-5550-0102",
             city="London", country="GB", loyaltyTier="Gold", loyaltyPoints=64250,
             accountStatus="Active", memberSince="2019-09-02"),
    Customer(customerId="C1003", name="Priya Nair", email="priya.nair@example.com", phone="+91-22-5550-0103",
             city="Mumbai", country="IN", loyaltyTier="Silver", loyaltyPoints=21800,
             accountStatus="Active", memberSince="2021-01-19"),
    Customer(customerId="C1004", name="Luca Rossi", email="luca.rossi@example.com", phone="+39-06-5550-0104",
             city="Rome", country="IT", loyaltyTier="Guest", loyaltyPoints=1200,
             accountStatus="Suspended", memberSince="2023-06-30"),
    Customer(customerId="C1005", name="Omar Haddad", email="omar.haddad@example.com", phone="+971-4-555-0105",
             city="Dubai", country="AE", loyaltyTier="Gold", loyaltyPoints=73900,
             accountStatus="Active", memberSince="2018-12-05"),
]}


@lru_cache
def get_validator():
    return EntraTokenValidator(AuthSettings.from_env())


def require_token(request: Request):
    return get_validator()(request)


Claims = Annotated[dict, Depends(require_token)]

app = FastAPI(
    title="AFG Customer API",
    version="1.0.0",
    description="Mock customer directory. Requires a Microsoft Entra ID token with the Customers.Read.All app role.",
    servers=[{"url": "/"}],
)
app.openapi_version = "3.0.3"  # API Management imports OpenAPI 3.0 definitions

@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}


@app.get(
    "/customers",
    operation_id="search-customers",
    summary="Search customers",
    description="Search customers by (partial) name. Returns up to 10 matches with id, name, city and loyalty tier.",
    response_model=list[Customer],
)
def search_customers(
    claims: Claims,
    name: Annotated[str, Query(min_length=1, max_length=100, description="Full or partial customer name.")],
):
    needle = name.strip().lower()
    matches = [c for c in CUSTOMERS.values() if needle in c.name.lower()][:10]
    _audit(claims, "search", needle)
    return matches


@app.get(
    "/customers/{customerId}",
    operation_id="get-customer",
    summary="Get customer details",
    description="Get full details for one customer by customer ID (for example C1001).",
    response_model=Customer,
)
def get_customer(
    claims: Claims,
    customerId: Annotated[str, Path(pattern=r"^C\d{4}$", description="Customer ID, for example C1001.")],
):
    customer = CUSTOMERS.get(customerId.upper())
    _audit(claims, "get", customerId)
    if not customer:
        raise HTTPException(status_code=404, detail=f"Customer {customerId} not found.")
    return customer


def _audit(claims, action, target):
    # Caller identity only (no token contents): which app called, as which principal.
    logger.warning("audit action=%s target=%s caller_app=%s caller_oid=%s",
                   action, target, claims.get("azp") or claims.get("appid"), claims.get("oid"))
