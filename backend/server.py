from fastapi import FastAPI, APIRouter, HTTPException, UploadFile, File, Depends, Form, Body, Query, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
import asyncio
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorGridFSBucket
import copy
import pypdf
import os
import io
import base64
import logging
import bcrypt
import secrets
import shutil
import time
from html.parser import HTMLParser
from pathlib import Path
from pydantic import BaseModel, Field, ConfigDict, EmailStr
from typing import List, Optional, Union, Any, Dict
from datetime import datetime, timezone, date, timedelta
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
try:
    if os.path.exists(str(Path(__file__).parent / 'fonts' / 'LiberationSans-Regular.ttf')):
        pdfmetrics.registerFont(TTFont('DejaVuSans', str(Path(__file__).parent / 'fonts' / 'LiberationSans-Regular.ttf')))
        pdfmetrics.registerFont(TTFont('DejaVuSans-Bold', str(Path(__file__).parent / 'fonts' / 'LiberationSans-Bold.ttf')))
    elif os.path.exists('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'):
        pdfmetrics.registerFont(TTFont('DejaVuSans', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))
        pdfmetrics.registerFont(TTFont('DejaVuSans-Bold', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'))
except Exception as e:
    pass
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, Frame, KeepInFrame, Table, TableStyle
from auth import get_current_user_safe

ROOT_DIR = Path(__file__).parent

pdfmetrics.registerFont(TTFont('Roboto', str(Path(__file__).parent / 'fonts' / 'Roboto-Regular.ttf')))
pdfmetrics.registerFont(TTFont('Roboto-Bold', str(Path(__file__).parent / 'fonts' / 'Roboto-Bold.ttf')))
pdfmetrics.registerFont(TTFont('Roboto-Medium', str(Path(__file__).parent / 'fonts' / 'Roboto-Medium.ttf')))
pdfmetrics.registerFontFamily('Roboto', normal='Roboto', bold='Roboto-Bold', italic='Roboto', boldItalic='Roboto-Bold')

load_dotenv(ROOT_DIR / '.env')

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

app = FastAPI(title="Creator Consultant API")

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

# Auth: /api/auth/* — public (login) + JWT-protected (others)
import auth as auth_module  # noqa: E402
auth_module.init(db)
auth_public_router = APIRouter(prefix="/api")
auth_public_router.include_router(auth_module.router)

def _parse_bool(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.lower() in ("true", "1", "yes", "t")
    if isinstance(val, (int, float)):
        return bool(val)
    return False


# Main API router — every endpoint here requires a valid JWT
api_router = APIRouter(prefix="/api", dependencies=[Depends(auth_module.get_current_user)])


# ---------------------- HELPERS ----------------------
GST_STATE_CODES = {
  "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
  "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
  "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
  "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
  "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat",
  "25": "Daman and Diu", "26": "Dadra and Nagar Haveli", "27": "Maharashtra", "28": "Andhra Pradesh (Old)",
  "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu",
  "34": "Puducherry", "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh",
  "38": "Ladakh"
}

def format_place_of_supply(pos: str, gstin: str = "") -> str:
    code = (pos or "").strip()
    if not code and gstin and len(gstin) >= 2:
        code = gstin[:2]
    if not code:
        return ""
    if code.isdigit():
        code = code.zfill(2)
    return GST_STATE_CODES.get(code, code)


COMPANY_GST_STATE_CODE = "27"  # Maharashtra — from company GSTIN 27AASFC7539E1Z2
_STATE_NAME_TO_CODE = {v.strip().lower(): k for k, v in GST_STATE_CODES.items()}


def _supply_state_code(inv: dict) -> str:
    """State code of the place of supply: explicit place_of_supply (code or name), else client GSTIN prefix."""
    pos = (inv.get("place_of_supply") or "").strip()
    if pos.isdigit():
        return pos.zfill(2)
    if pos and pos.lower() in _STATE_NAME_TO_CODE:
        return _STATE_NAME_TO_CODE[pos.lower()]
    gstin = (inv.get("client_gstin") or "").strip()
    if len(gstin) >= 2 and gstin[:2].isdigit():
        return gstin[:2]
    return ""


def _resolve_gst_type(inv: dict) -> str:
    """'igst' for inter-state supply, otherwise 'cgst_sgst'. Honours a manual override."""
    forced = (inv.get("gst_type") or "auto").lower()
    if forced in ("igst", "cgst_sgst"):
        return forced
    code = _supply_state_code(inv)
    return "igst" if code and code != COMPANY_GST_STATE_CODE else "cgst_sgst"

# ---------------------- MODELS ----------------------
class JobTypeIn(BaseModel):
    name: str
    greetings: Optional[str] = ""

class JobType(JobTypeIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedJobTypes(BaseModel):
    data: List[JobType]
    total: int

class UOMIn(BaseModel):
    uom_name: str
    must_be_whole_number: Optional[bool] = False
    enabled: Optional[bool] = True

class UOM(UOMIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedUOMs(BaseModel):
    data: List[UOM]
    total: int

class JobSubTypeIn(BaseModel):
    name: str
    parent_job_type_name: Optional[str] = ""
    description: Optional[str] = ""
    image: Optional[str] = None

class JobSubType(JobSubTypeIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedJobSubTypes(BaseModel):
    data: List[JobSubType]
    total: int

class TaxCategoryIn(BaseModel):
    title: str
    source_state: Optional[str] = ""
    disabled: bool = False
    is_inter_state: bool = False
    is_reverse_charge: bool = False

class TaxCategory(TaxCategoryIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedTaxCategories(BaseModel):
    data: List[TaxCategory]
    total: int

class TaxChargeRow(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: Optional[str] = "On Net Total"
    account_head: str
    tax_rate: Optional[float] = 0.0
    amount: Optional[float] = 0.0
    total: Optional[float] = 0.0

class SalesTaxTemplateIn(BaseModel):
    title: str
    company: str
    tax_category: Optional[str] = ""
    is_default: bool = False
    disabled: bool = False
    taxes: List[TaxChargeRow] = []

class SalesTaxTemplate(SalesTaxTemplateIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedSalesTaxTemplates(BaseModel):
    data: List[SalesTaxTemplate]
    total: int

class PaymentTermDetail(BaseModel):
    model_config = ConfigDict(extra="ignore")
    payment_term: Optional[str] = ""
    payment_term_name: Optional[str] = ""
    description: Optional[str] = ""
    invoice_portion: float = 0.0
    due_date_based_on: Optional[str] = "Day(s) after invoice date"
    credit_days: int = 0
    credit_months: int = 0
    mode_of_payment: Optional[str] = ""
    discount_type: Optional[str] = ""
    discount: float = 0.0
    discount_validity_based_on: Optional[str] = "Day(s) after invoice date"
    discount_validity: int = 0

class PaymentTermIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    payment_term_name: Optional[str] = ""
    payment_term: Optional[str] = ""
    invoice_portion: float = 0.0
    due_date_based_on: Optional[str] = "Day(s) after invoice date"
    credit_days: int = 0
    credit_months: int = 0
    mode_of_payment: Optional[str] = ""
    description: Optional[str] = ""
    discount_type: Optional[str] = ""
    discount: float = 0.0
    discount_validity_based_on: Optional[str] = "Day(s) after invoice date"
    discount_validity: int = 0
    assigned_to: List[str] = []
    attachments: List[dict] = []
    tags: List[str] = []
    shared_with: List[str] = []
    comments: List[dict] = []
    likes_users: List[str] = []
    followers: List[str] = []
    likes_count: int = 0

class PaymentTermMaster(PaymentTermIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedPaymentTerms(BaseModel):
    data: List[PaymentTermMaster]
    total: int

class PaymentTermsTemplateIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    template_name: str
    allocate_payment_based_on_payment_terms: bool = False
    terms: List[PaymentTermDetail] = []
    assigned_to: List[str] = []
    attachments: List[dict] = []
    tags: List[str] = []
    shared_with: List[str] = []
    comments: List[dict] = []
    likes_users: List[str] = []
    followers: List[str] = []
    likes_count: int = 0

class PaymentTermsTemplate(PaymentTermsTemplateIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedPaymentTermsTemplates(BaseModel):
    data: List[PaymentTermsTemplate]
    total: int

class TermsAndConditionsIn(BaseModel):
    title: str
    disabled: bool = False
    selling: bool = False
    buying: bool = False
    hr: bool = False
    terms: str = ""

class TermsAndConditions(TermsAndConditionsIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedTermsAndConditions(BaseModel):
    data: List[TermsAndConditions]
    total: int


class TestTemplateItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    test_name: Optional[str] = ""
    points: Optional[Union[float, int, str]] = ""
    test_image: Optional[str] = ""
    test_description: Optional[str] = ""

class TestTemplateIn(BaseModel):
    test_name: str
    job_type: str = ""
    job_sub_type: str = ""
    test_details: List[TestTemplateItem] = Field(default_factory=list)

class TestTemplate(TestTemplateIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedTestTemplates(BaseModel):
    data: List[TestTemplate]
    total: int

class LetterHeadIn(BaseModel):
    name: str
    disabled: bool = False
    is_default: bool = False
    phone: Optional[str] = "9987076241"
    email: Optional[str] = "project@creatorconsultant.net"
    address_line1: Optional[str] = "A-001, Siddhivinayak Park, Sector 8A,"
    address_line2: Optional[str] = "Plot No. 21, Airoli, Navi Mumbai - 400 708."
    content: str = ""
    footer_content: str = ""
    image: Optional[str] = ""
    footer_image: Optional[str] = ""

class LetterHead(LetterHeadIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedLetterHeads(BaseModel):
    data: List[LetterHead]
    total: int

class PrintHeadingIn(BaseModel):
    print_heading: str
    description: str = ""

class PrintHeading(PrintHeadingIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedPrintHeadings(BaseModel):
    data: List[PrintHeading]
    total: int

class OpportunityTypeIn(BaseModel):
    name: str

class OpportunityType(OpportunityTypeIn):
    id: str

class OpportunityIn(BaseModel):
    name: str
    party_name: str
    opportunity_type: str = ""
    status: str = "Open"

class Opportunity(OpportunityIn):
    id: str
    created_at: datetime

class EmailTemplateIn(BaseModel):
    name: str
    subject: str
    use_html: bool = False
    response: str

class EmailTemplate(EmailTemplateIn):
    id: str
    created_at: datetime
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = None
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = None
    last_edited_at: Optional[datetime] = None

class PaginatedEmailTemplates(BaseModel):
    data: List[EmailTemplate]
    total: int

class SalesPersonTargetItem(BaseModel):
    item_group: str = ""
    fiscal_year: str = ""
    target_qty: float = 0
    target_amount: float = 0
    target_distribution: str = ""

class SalesPersonIn(BaseModel):
    sales_person_name: str
    employee: str = ""
    parent_sales_person: str = ""
    commission_rate: float = 0
    is_group: bool = False
    enabled: bool = True
    targets: List[SalesPersonTargetItem] = []

class SalesPerson(SalesPersonIn):
    id: str
    created_at: datetime
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = None
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = None
    last_edited_at: Optional[datetime] = None


class LeadIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    lead_name: str
    company_name: Optional[str] = ""
    email_id: Optional[str] = ""
    mobile_no: Optional[str] = ""
    status: Optional[str] = "Lead"
    source: Optional[str] = "Cold Calling"
    party: Optional[str] = ""
    name: Optional[str] = ""

class Lead(LeadIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    created_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""

class PaginatedLeads(BaseModel):
    data: List[Lead]
    total: int


class ItemIn(BaseModel):
    item_code: str
    item_group: str
    hsn_sac: str
    default_uom: str
    maintain_stock: bool = False
    is_fixed_asset: bool = False
    item_name: Optional[str] = ""
    description: Optional[str] = ""
    standard_rate: Optional[float] = 0.0
    lumpsum_amount: Optional[float] = 0.0
    is_nil_exempt: bool = False
    is_non_gst: bool = False
    image: Optional[str] = ""

class Item(ItemIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedItems(BaseModel):
    data: List[Item]
    total: int

class ScopeOfWorkIn(BaseModel):
    job_type_name: str
    job_sub_type_name: Optional[str] = ""
    details: str

class ScopeOfWork(ScopeOfWorkIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    name: Optional[str] = "" # E.g. Design-MS Shed
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str

class PaginatedScopeOfWorks(BaseModel):
    data: List[ScopeOfWork]
    total: int
class AddressIn(BaseModel):
    link_document_type: str = "Customer"
    link_name: str
    gstin: Optional[str] = ""
    address_type: str = "Billing"
    gst_category: str = "Unregistered"
    is_primary_address: Optional[bool] = False
    is_shipping_address: Optional[bool] = False
    is_your_company_address: Optional[bool] = False
    disabled: Optional[bool] = False
    postal_code: str
    city: str
    address_line1: str
    address_line2: Optional[str] = ""
    state: str
    country: str = "India"
    address_title: Optional[str] = ""
    email: Optional[str] = ""
    phone: Optional[str] = ""
    fax: Optional[str] = ""
    tax_category: Optional[str] = ""

class Address(AddressIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_at: str

class PaginatedAddresses(BaseModel):
    data: List[Address]
    total: int

class SiteAddressIn(BaseModel):
    gstin: Optional[str] = ""
    address_type: str = "Site"
    gst_category: str = "Unregistered"
    is_primary_address: Optional[bool] = False
    is_shipping_address: Optional[bool] = False
    is_your_company_address: Optional[bool] = False
    disabled: Optional[bool] = False
    postal_code: str
    city: str
    address_line1: str
    address_line2: Optional[str] = ""
    state: str
    country: str = "India"
    address_title: Optional[str] = ""

class SiteAddress(SiteAddressIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""

class PaginatedSiteAddresses(BaseModel):
    data: List[SiteAddress]
    total: int


class ContactEmail(BaseModel):
    email_id: str
    is_primary: bool = False

class ContactNumber(BaseModel):
    number: str
    is_primary_phone: bool = False
    is_primary_mobile: bool = False

class ContactLink(BaseModel):
    link_document_type: str
    link_name: str
    link_title: Optional[str] = ""

class ContactIn(BaseModel):
    first_name: str
    middle_name: Optional[str] = ""
    last_name: Optional[str] = ""
    status: str = "Passive"
    salutation: Optional[str] = ""
    designation: Optional[str] = ""
    gender: Optional[str] = ""
    user_id: Optional[str] = ""
    address: Optional[str] = ""
    company_name: Optional[str] = ""
    sync_with_google_contacts: bool = False
    emails: List[ContactEmail] = []
    numbers: List[ContactNumber] = []
    links: List[ContactLink] = []
    is_primary_contact: bool = False
    is_billing_contact: bool = False
    department: Optional[str] = ""
    unsubscribed: bool = False

class Contact(ContactIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_at: str

class PaginatedContacts(BaseModel):
    data: List[Contact]
    total: int

class ClientIn(BaseModel):
    name: str
    phone: Optional[str] = ""
    email: Optional[str] = ""
    company: Optional[str] = ""
    address: Optional[str] = ""
    gstin: Optional[str] = ""
    pan: Optional[str] = ""
    place_of_supply: Optional[str] = ""
    gst_type: Optional[str] = ""
    principal_address: Optional[str] = ""


class Client(ClientIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_at: str


class PaginatedClients(BaseModel):
    data: List[Client]
    total: int


class ArchitectIn(BaseModel):
    name: str
    phone: Optional[str] = ""
    email: Optional[str] = ""
    firm: Optional[str] = ""
    address: Optional[str] = ""
    gstin: Optional[str] = ""
    pan: Optional[str] = ""
    place_of_supply: Optional[str] = ""


class Architect(ArchitectIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_at: str


class ProjectIn(BaseModel):
    name: str
    job_no: Optional[str] = ""
    client_id: Optional[str] = None
    architect_id: Optional[str] = None
    site_location: Optional[str] = ""
    quoted_amount: float = 0.0
    status: Optional[str] = "Outstanding"  # Outstanding / Settled
    notes: Optional[str] = ""
    assigned_engineer_ids: List[str] = []


class Project(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    project_code: str = ""  # e.g. CC-0001
    job_no: str = ""
    name: str
    client_id: Optional[str] = None
    client_name: Optional[str] = ""
    client_phone: Optional[str] = ""
    client_email: Optional[str] = ""
    architect_id: Optional[str] = None
    architect_name: Optional[str] = ""
    architect_phone: Optional[str] = ""
    architect_email: Optional[str] = ""
    site_location: str = ""
    quoted_amount: Optional[float] = 0.0
    received_amount: Optional[float] = 0.0
    outstanding_amount: Optional[float] = 0.0
    status: str = "Outstanding"
    notes: str = ""
    archived: bool = False
    assigned_engineer_ids: List[str] = []
    # Offer linkage (optional — filled when a project is created from an offer)
    offer_id: Optional[str] = None
    offer_code: Optional[str] = ""
    offer_type: Optional[str] = ""
    offer_file_path: Optional[str] = ""
    # Edit tracking
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    created_at: str


class PaginatedProjects(BaseModel):
    data: List[Project]
    total: int


class OfferIn(BaseModel):
    offer_type: str  # RCC / Steel / Audit / Other
    custom_type: Optional[str] = ""  # when offer_type == "Other"
    client_id: Optional[str] = None
    description: Optional[str] = ""
    site_location: Optional[str] = ""
    base_amount: float = 0.0  # pre-GST
    gst_percent: float = 18.0
    file_path: Optional[str] = ""  # path on user's PC, e.g. D:\Offers\2026\audit.pdf
    status: Optional[str] = "Pending"  # Pending / Accepted / Rejected
    offer_date: Optional[str] = None  # ISO
    notes: Optional[str] = ""
    reference_no: Optional[str] = ""  # like STR/AUDIT/2026/023
    # Editable PDF content — all optional; defaults used when blank
    subject: Optional[str] = ""  # overrides auto-generated SUBJECT line
    scope_of_work: Optional[str] = ""  # multiline scope block (overrides description for PDF)
    payment_schedule: Optional[List[dict]] = None  # [{label, percent}] — if empty, 50/50 default
    terms_conditions: Optional[List[str]] = None  # list of T&C bullets — if empty, defaults
    bank_details: Optional[str] = ""  # overrides default bank line
    signature_name: Optional[str] = ""  # overrides "Mr. Rutvij Patel..."
    company_header: Optional[str] = ""  # overrides "CREATOR RCC CONSULTANT LLP"
    company_tagline: Optional[str] = ""
    company_address: Optional[str] = ""
    intro_paragraph: Optional[str] = ""  # overrides default intro


class Offer(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    offer_code: str  # OFR-0001
    offer_type: str
    custom_type: str = ""
    effective_type: str = ""  # convenience: the type to display (custom_type if type == Other else offer_type)
    client_id: Optional[str] = None
    client_name: Optional[str] = ""
    client_phone: Optional[str] = ""
    client_email: Optional[str] = ""
    description: str = ""
    site_location: str = ""
    base_amount: float = 0.0
    gst_percent: float = 18.0
    gst_amount: float = 0.0
    total_amount: float = 0.0
    file_path: str = ""
    status: str = "Pending"
    offer_date: str = ""
    reference_no: str = ""
    notes: str = ""
    # Editable PDF content
    subject: str = ""
    scope_of_work: str = ""
    payment_schedule: List[dict] = Field(default_factory=list)
    terms_conditions: List[str] = Field(default_factory=list)
    bank_details: str = ""
    signature_name: str = ""
    company_header: str = ""
    company_tagline: str = ""
    company_address: str = ""
    intro_paragraph: str = ""
    linked_project_id: Optional[str] = None
    linked_project_code: Optional[str] = ""
    created_at: str


class PaymentIn(BaseModel):
    project_id: str
    amount: float
    payment_date: Optional[str] = None  # ISO string
    notes: Optional[str] = ""
    invoice_no: Optional[str] = ""
    taxable_amount: Optional[float] = None


class Payment(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    project_id: str
    project_code: str
    amount: float
    taxable_amount: Optional[float] = None
    payment_date: str
    notes: str = ""
    invoice_no: Optional[str] = ""
    receipt_ref: Optional[str] = None
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    edit_history: Optional[List[dict]] = None
    created_at: str



# ---------------------- SITE VISIT (Engineer) MODELS ----------------------

class SiteVisitTemplateIn(BaseModel):
    name: str
    description: Optional[str] = ""
    checklist: List[str] = []  # e.g. ["Size of members as per drawing", "Reinforcement - Dia, No of bars", ...]


class SiteVisitTemplate(SiteVisitTemplateIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    created_at: str


class ChecklistItem(BaseModel):
    label: str
    compliance: str = "yes"  # yes | no | na
    remark: Optional[str] = ""


class SiteVisitPhoto(BaseModel):
    data_url: Optional[str] = ""  # base64 image (legacy / inline use)
    url: Optional[str] = ""  # /api/uploads/site-visits/<filename> (preferred)
    caption: Optional[str] = ""
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    geo_accuracy: Optional[float] = None
    captured_at: Optional[str] = ""  # ISO timestamp from the engineer's device


class SiteVisitIn(BaseModel):
    template_id: Optional[str] = None
    template_name: Optional[str] = ""
    job_no: Optional[str] = ""
    project_id: Optional[str] = None
    inspection_title: str
    visit_date: Optional[str] = None  # ISO date
    customer: Optional[str] = ""
    plot_no: Optional[str] = ""           # kept for backward-compat with older visits
    site_location: Optional[str] = ""     # NEW — auto-filled from linked project
    drg_no: Optional[str] = ""
    revision: Optional[str] = ""
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    geo_accuracy: Optional[float] = None
    checklist: List[ChecklistItem] = []
    observations: List[str] = []
    photos: List[SiteVisitPhoto] = []
    engineer_name: Optional[str] = ""
    engineer_signature: Optional[str] = ""  # base64 data URL of signature pad
    site_person_name: Optional[str] = ""
    site_person_phone: Optional[str] = ""
    site_person_signature: Optional[str] = ""
    status: str = "submitted"  # draft | submitted


class SiteVisit(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    visit_code: str  # SV-0001
    project_visit_no: Optional[int] = None  # per-project running number (1, 2, 3…)
    template_id: Optional[str] = None
    template_name: str = ""
    job_no: str = ""
    project_id: Optional[str] = None
    project_code: Optional[str] = ""
    project_name: Optional[str] = ""
    inspection_title: str = ""
    visit_date: Optional[str] = None
    customer: str = ""
    plot_no: str = ""
    site_location: str = ""
    drg_no: str = ""
    revision: str = ""
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    geo_accuracy: Optional[float] = None
    checklist: List[ChecklistItem] = []
    observations: List[str] = []
    photos: List[SiteVisitPhoto] = []
    engineer_name: str = ""
    engineer_signature: str = ""
    site_person_name: str = ""
    site_person_phone: str = ""
    site_person_signature: str = ""
    status: str = "submitted"
    is_pinned: bool = False
    public_token: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_at: str


class PaginatedSiteVisits(BaseModel):
    data: List[SiteVisit]
    total: int


class CompanyDetailsIn(BaseModel):
    name: str
    address: str
    gstin: str
    mobile: str
    pan: str
    email: str
    bank_name: str
    bank_account_name: str
    bank_ifsc: str
    bank_account_no: str
    bank_branch: str
    upi_id: str
    qr_code_url: Optional[str] = ""
    company_logo_url: Optional[str] = ""


class InvoiceProjectLink(BaseModel):
    project_id: str
    amount: float = 0.0  # taxable share of this line allotted to the project


class InvoiceItem(BaseModel):
    service_description: str
    qty: float = 1.0
    rate: float
    project_links: Optional[List[InvoiceProjectLink]] = []

MAX_INVOICE_ITEMS = 30

class InvoiceIn(BaseModel):
    type: str # "proforma" or "tax"
    invoice_date: str # "YYYY-MM-DD"
    expiry_date: Optional[str] = ""
    hsn_code: str = "998332"
    client_id: str
    client_name: str
    client_company: Optional[str] = ""
    client_address: Optional[str] = ""
    client_gstin: Optional[str] = ""
    client_mobile: Optional[str] = ""
    client_pan: Optional[str] = ""
    place_of_supply: Optional[str] = ""
    project_id: Optional[str] = ""
    
    # Legacy fields (kept for backward compatibility)
    service_description: Optional[str] = ""
    qty: Optional[float] = 1.0
    rate: Optional[float] = 0.0
    
    # New items array
    items: Optional[List[InvoiceItem]] = []
    
    gst_percent: float = 18.0
    gst_type: Optional[str] = "auto"  # auto | cgst_sgst | igst
    discount_type: Optional[str] = "amount"  # amount | percent
    discount_value: Optional[float] = 0.0
    tds_percent: float = 10.0
    tds_section: str = "194J"
    received_amount: float = 0.0
    po_no: Optional[str] = ""
    invoice_no: Optional[str] = None  # only honoured on edit, admin only


class Invoice(InvoiceIn):
    id: str
    invoice_no: str
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str


class PaginatedInvoices(BaseModel):
    data: List[Invoice]
    total: int


# ---------------------- RECEIPT (Without-Bill Collection) MODELS ----------------------

class ReceiptIn(BaseModel):
    date: str  # YYYY-MM-DD
    client_id: Optional[str] = ""
    client_name: Optional[str] = ""
    project_id: Optional[str] = ""
    project_name: Optional[str] = ""
    description: Optional[str] = ""
    amount: float = 0.0
    mode: Optional[str] = "cash"  # cash | bank | upi | cheque | other
    reference: Optional[str] = ""
    notes: Optional[str] = ""


class Receipt(ReceiptIn):
    id: str
    receipt_no: Optional[str] = ""
    attachment_filename: Optional[str] = ""
    attachment_name: Optional[str] = ""
    attachment_content_type: Optional[str] = ""
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str


class QuotationItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    item_code: Optional[str] = ""
    item_name: Optional[str] = ""
    description: Optional[str] = ""
    qty: Optional[Union[float, int, str]] = 1.0
    rate: Optional[Union[float, int, str]] = 0.0
    amount: Optional[Union[float, int, str]] = 0.0
    uom: Optional[str] = "Nos"
    conversion_factor: Optional[Union[float, int, str]] = 1.0
    stock_uom: Optional[str] = "Nos"
    stock_qty: Optional[Union[float, int, str]] = 0.0
    qty_warehouse: Optional[Union[float, int, str]] = 0.0
    qty_company: Optional[Union[float, int, str]] = 0.0
    price_list_rate: Optional[Union[float, int, str]] = 0.0
    rate_of_stock_uom: Optional[Union[float, int, str]] = 0.0
    is_free_item: bool = False
    is_alternative: bool = False
    item_tax_template: Optional[str] = ""
    valuation_rate: Optional[Union[float, int, str]] = 0.0
    gross_profit: Optional[Union[float, int, str]] = 0.0
    weight_per_unit: Optional[Union[float, int, str]] = 0.0
    total_weight: Optional[Union[float, int, str]] = 0.0
    weight_uom: Optional[str] = ""
    warehouse: Optional[str] = ""
    against_blanket_order: bool = False
    projected_qty: Optional[Union[float, int, str]] = 0.0
    additional_notes: Optional[str] = ""
    page_break: bool = False
    hsn_sac: Optional[str] = ""
    is_nil_exempt: bool = False
    is_non_gst: bool = False
    image: Optional[str] = ""
    taxable_value: Optional[Union[float, int, str]] = 0.0


class PaymentScheduleItem(BaseModel):
    model_config = ConfigDict(extra="allow")
    payment_term: Optional[str] = ""
    description: Optional[str] = ""
    due_date: Optional[str] = ""
    invoice_portion: Optional[Union[float, int, str]] = 0.0
    value: Optional[Union[float, int, str]] = 0.0

class SalesOrderIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    transaction_date: str
    valid_till: Optional[str] = ""
    client_id: str
    client_name: str
    client_gstin: Optional[str] = ""
    client_address: Optional[str] = ""
    place_of_supply: Optional[str] = ""
    items: List[dict] = []
    total_qty: float = 0.0
    total_net_weight: float = 0.0
    net_total: float = 0.0
    total_taxes_and_charges: float = 0.0
    grand_total: float = 0.0
    rounded_total: float = 0.0
    rounding_adjustment: float = 0.0
    in_words: str = ""
    taxes: List[dict] = []
    is_lumpsum: bool = False
    payment_schedule: List[dict] = []
    company: str = "Nova Gadget House"
    currency: str = "INR"
    order_type: str = "Sales"
    status: str = "Draft"
    quotation_ref: str = ""

class SalesOrder(SalesOrderIn):
    id: str
    created_at: str
    updated_at: str
    created_by_username: str = "Administrator"
    assigned_to: List[str] = []
    attachments: List[dict] = []
    tags: List[str] = []
    shared_with: List[str] = []



class BulkActionPayload(BaseModel):
    action: str
    ids: List[str]
    assignee: Optional[str] = None
    tags: Optional[List[str]] = []

class QuotationIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    transaction_date: str
    client_id: str
    client_name: str
    client_gstin: Optional[str] = ""
    client_address: Optional[str] = ""
    place_of_supply: Optional[str] = ""
    subject: Optional[str] = ""
    items: List[QuotationItem] = []
    test_details: List[TestTemplateItem] = Field(default_factory=list)
    scope_of_work_details: Optional[str] = ""
    scope_of_work_template: Optional[str] = ""
    gst_percent: float = 18.0
    grand_total: Optional[Union[float, int]] = 0.0
    total_taxes_and_charges: Optional[Union[float, int]] = 0.0
    in_words: Optional[str] = ""
    status: str = "Draft"
    is_lumpsum: bool = False
    order_lost_reason: Optional[str] = ""
    
    # Custom fields from ERPNext Details
    series: str = "SAL-QTN-.YYYY.-"
    quotation_to: str = "Customer"
    job_type: Optional[str] = ""
    job_sub_type: Optional[str] = ""
    greetings: Optional[str] = ""
    
    # Address & Contact fields
    customer_address: Optional[str] = ""
    address_display: Optional[str] = ""
    contact_person: Optional[str] = ""
    contact_display: Optional[str] = ""
    contact_mobile: Optional[str] = ""
    contact_email: Optional[str] = ""
    
    # Terms fields
    payment_terms_template: Optional[str] = ""
    payment_schedule: List[PaymentScheduleItem] = []
    tc_name: Optional[str] = ""
    terms: Optional[str] = ""
    
    # More Info fields
    utm_source: Optional[str] = ""
    utm_medium: Optional[str] = ""
    utm_campaign: Optional[str] = ""
    utm_content: Optional[str] = ""
    opportunity: Optional[str] = ""
    supplier_quotation: Optional[str] = ""
    auto_repeat: Optional[str] = ""
    letter_head: Optional[str] = ""
    group_same_items: bool = False
    select_print_heading: Optional[str] = ""
    language: Optional[str] = ""
    internal_notes: Optional[str] = ""


class Quotation(QuotationIn):
    model_config = ConfigDict(extra="allow")
    id: str
    quotation_no: str
    created_by_user_id: Optional[str] = None
    created_by_username: Optional[str] = ""
    created_at: str


class PaginatedQuotations(BaseModel):
    data: List[Quotation]
    total: int


class DocumentTypeIn(BaseModel):
    name: str
    prefix: str  # e.g. "QT", "STAB" — used inside STR/{prefix}/{YYYY}/{counter:03}
    description: Optional[str] = ""
    year_reset: bool = True


class DocumentType(DocumentTypeIn):
    model_config = ConfigDict(extra="ignore")
    id: str
    counter: int = 0
    last_year: int = 0
    created_at: str


class DocumentIn(BaseModel):
    doc_type_id: str
    doc_number: Optional[str] = ""  # auto-generated if blank
    document_date: Optional[str] = None  # ISO date string
    client_id: Optional[str] = None
    architect_id: Optional[str] = None
    plot_place: Optional[str] = ""
    phase: Optional[str] = ""
    number_field: Optional[str] = ""  # the "Number" field on the form (free-text)
    remark: Optional[str] = ""
    contact_person: Optional[str] = ""
    mobile: Optional[str] = ""
    other_comments: Optional[str] = ""
    update_date: Optional[str] = None  # ISO date string


class Document(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    doc_type_id: str
    doc_type_name: str
    doc_number: str
    document_date: Optional[str] = None
    client_id: Optional[str] = None
    client_name: Optional[str] = ""
    client_phone: Optional[str] = ""
    architect_id: Optional[str] = None
    architect_name: Optional[str] = ""
    architect_phone: Optional[str] = ""
    plot_place: str = ""
    phase: str = ""
    number_field: str = ""
    remark: str = ""
    contact_person: str = ""
    mobile: str = ""
    other_comments: str = ""
    update_date: Optional[str] = None
    archived: bool = False
    status: str = "pending"  # pending | confirmed | on_hold | cancelled
    confirmed: bool = False
    linked_project_id: Optional[str] = None
    linked_project_code: Optional[str] = ""
    linked_project_name: Optional[str] = ""
    linked_audit_id: Optional[str] = None
    linked_audit_code: Optional[str] = ""
    linked_audit_offer: Optional[str] = ""
    confirmed_at: Optional[str] = None
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_at: str


class PaginatedDocuments(BaseModel):
    data: List[Document]
    total: int
    page: int
    limit: int
    total_pages: int




# ---------------------- HELPERS ----------------------
import uuid


def _new_id() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _next_project_code() -> str:
    """Get next sequential project code like CC-0001."""
    doc = await db.counters.find_one_and_update(
        {"_id": "project_code"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    # If just created, seq will be 1
    seq = doc.get("seq", 1) if doc else 1
    return f"CC-{seq:04d}"


async def _next_offer_code() -> str:
    """Get next sequential offer code like OFR-0001."""
    doc = await db.counters.find_one_and_update(
        {"_id": "offer_code"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    seq = doc.get("seq", 1) if doc else 1
    return f"OFR-{seq:04d}"


async def _enrich_project(p: dict, client_map: Optional[dict] = None, architect_map: Optional[dict] = None) -> dict:
    """Attach client and architect names, compute outstanding.
    If client_map/architect_map are provided, use them (batch mode, no DB queries).
    Otherwise fall back to per-doc DB fetch (single-project mode).
    """
    cid = p.get("client_id")
    if cid:
        if client_map is not None:
            c = client_map.get(cid)
        else:
            c = await db.clients.find_one({"id": cid}, {"_id": 0})
        p["client_name"] = (c.get("name") if c else "") or ""
        p["client_phone"] = (c.get("phone") if c else "") or ""
        p["client_email"] = (c.get("email") if c else "") or ""
    else:
        p["client_name"] = ""
        p["client_phone"] = ""
        p["client_email"] = ""
    aid = p.get("architect_id")
    if aid:
        if architect_map is not None:
            a = architect_map.get(aid)
        else:
            a = await db.architects.find_one({"id": aid}, {"_id": 0})
        p["architect_name"] = (a.get("name") if a else "") or ""
        p["architect_phone"] = (a.get("phone") if a else "") or ""
        p["architect_email"] = (a.get("email") if a else "") or ""
    else:
        p["architect_name"] = ""
        p["architect_phone"] = ""
        p["architect_email"] = ""
    p["quoted_amount"] = float(p.get("quoted_amount", 0) or 0)
    p["received_amount"] = float(p.get("received_amount", 0) or 0)
    p["outstanding_amount"] = round(p["quoted_amount"] - p["received_amount"], 2)
    p["archived"] = bool(p.get("archived", False))
    # auto-update status
    if p["outstanding_amount"] <= 0 and p["quoted_amount"] > 0:
        p["status"] = "Settled"
    elif p.get("status") not in ("Settled", "Outstanding"):
        p["status"] = "Outstanding"
    return p


async def _recalculate_project_received(project_id: str):
    payments = await db.payments.find({"project_id": project_id}, {"_id": 0}).to_list(10000)
    received_amount = 0.0
    for p in payments:
        tax_amt = p.get("taxable_amount")
        if tax_amt is not None:
            received_amount += float(tax_amt)
        else:
            received_amount += float(p.get("amount", 0))
            
    project = await db.projects.find_one({"id": project_id}, {"_id": 0})
    if project:
        quoted = float(project.get("quoted_amount", 0) or 0)
        outstanding = round(quoted - received_amount, 2)
        status = "Settled" if (outstanding <= 0 and quoted > 0) else "Outstanding"
        await db.projects.update_one(
            {"id": project_id},
            {"$set": {
                "received_amount": received_amount,
                "outstanding_amount": outstanding,
                "status": status
            }}
        )


async def _enrich_projects_batch(projects: List[dict]) -> List[dict]:
    """Efficiently enrich a list of projects by batch-loading clients and architects.
    Avoids N+1 DB queries.
    """
    if not projects:
        return projects
    client_ids = {p["client_id"] for p in projects if p.get("client_id")}
    architect_ids = {p["architect_id"] for p in projects if p.get("architect_id")}
    client_map = {}
    architect_map = {}
    if client_ids:
        clients = await db.clients.find({"id": {"$in": list(client_ids)}}, {"_id": 0}).to_list(len(client_ids))
        client_map = {c["id"]: c for c in clients}
    if architect_ids:
        architects = await db.architects.find({"id": {"$in": list(architect_ids)}}, {"_id": 0}).to_list(len(architect_ids))
        architect_map = {a["id"]: a for a in architects}
    for p in projects:
        await _enrich_project(p, client_map=client_map, architect_map=architect_map)
    return projects


# ---------------------- CLIENTS ----------------------
@api_router.get("/clients/verify-gstin/{gstin}")
async def verify_gstin(gstin: str, exclude_id: Optional[str] = None):
    query = {"gstin": {"$regex": f"^{gstin}$", "$options": "i"}}
    if exclude_id:
        query["id"] = {"$ne": exclude_id}
    existing = await db.clients.find_one(query)
    if existing:
        raise HTTPException(400, "GSTIN is already present. Please enter another GSTIN.")

    api_key = os.environ.get("GSTZEN_API_KEY")
    if not api_key:
        raise HTTPException(500, "GSTZEN_API_KEY is not configured on the server.")
    if len(gstin) != 15:
        raise HTTPException(400, "GSTIN must be exactly 15 characters.")
    
    import httpx
    url = "https://my.gstzen.in/api/gstin-validator/"
    headers = {
        "Content-Type": "application/json",
        "Token": api_key
    }
    payload = {"gstin": gstin}
    
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, headers=headers, json=payload, timeout=10.0)
            if resp.status_code != 200:
                raise HTTPException(resp.status_code, "Failed to reach GSTZen API")
            
            data = resp.json()
            api_message = data.get("message", "")
            
            if "Validator Subscription has exhausted" in api_message:
                raise HTTPException(400, "Subscription Limit Exhausted")
            if "Validator Subscription has expired" in api_message:
                raise HTTPException(400, "Subscription Period Expired")

            if data.get("status") == 0 or not data.get("valid"):
                raise HTTPException(400, "Invalid GSTIN.")
            
            company = data.get("company_details", {})
            
            # Format principal address
            pradr = company.get("pradr", {})
            adadr = company.get("adadr", [])
            
            addr_obj = {}
            if pradr and isinstance(pradr, dict):
                addr_obj = pradr.get("addr", pradr)
            elif adadr and isinstance(adadr, list) and len(adadr) > 0:
                addr_obj = adadr[0].get("addr", adadr[0]) if isinstance(adadr[0], dict) else {}

            principal_address = ""
            if isinstance(addr_obj, str):
                principal_address = addr_obj
            elif isinstance(addr_obj, dict):
                principal_address = ", ".join(filter(None, [
                    addr_obj.get("building_name") or addr_obj.get("bno") or addr_obj.get("bnm"),
                    addr_obj.get("building_number"),
                    addr_obj.get("floor_number") or addr_obj.get("flno"),
                    addr_obj.get("street") or addr_obj.get("st"),
                    addr_obj.get("loc"),
                    addr_obj.get("city") or addr_obj.get("dst"),
                    addr_obj.get("state_in_address") or addr_obj.get("stcd"),
                    addr_obj.get("pincode") or addr_obj.get("pncd")
                ]))
                if not principal_address:
                    principal_address = addr_obj.get("addr", "")
            
            return {
                "name": company.get("trade_name") or company.get("legal_name", ""),
                "pan": company.get("pan", ""),
                "gst_type": company.get("gst_type", ""),
                "place_of_supply": format_place_of_supply(company.get("state_info", {}).get("code", ""), gstin),
                "principal_address": principal_address
            }
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"GSTZen verification error: {str(e)}")
        raise HTTPException(500, f"Error verifying GSTIN: {str(e)}")

@api_router.get("/clients", response_model=List[Client])
async def list_clients():
    items = await db.clients.find({}, {"_id": 0}).sort("created_at", -1).to_list(None)
    return items


@api_router.get("/clients/paginated", response_model=PaginatedClients)
async def list_clients_paginated(
    page: int = 1, 
    limit: int = 25, 
    q: Optional[str] = None,
    sort_by: Optional[str] = "created_at",
    sort_dir: Optional[str] = "desc"
):
    skip = (page - 1) * limit
    query = {}
    if q:
        regex = {"$regex": q, "$options": "i"}
        query = {
            "$or": [
                {"name": regex},
                {"company": regex},
                {"phone": regex},
                {"email": regex},
                {"gstin": regex},
                {"pan": regex},
                {"place_of_supply": regex},
                {"address": regex}
            ]
        }
    
    total = await db.clients.count_documents(query)
    
    sort_order = -1 if sort_dir == "desc" else 1
    sort_field = sort_by if sort_by else "created_at"
    
    items = await db.clients.find(query, {"_id": 0}).sort(sort_field, sort_order).skip(skip).limit(limit).to_list(limit)
    
    return {"data": items, "total": total}


@api_router.get("/clients/recent", response_model=List[Client])
async def list_recent_clients(limit: int = 5):
    """Clients used on the most recently created projects/audits, newest first."""
    projs = await db.projects.find({"client_id": {"$nin": [None, ""]}}, {"_id": 0, "client_id": 1, "created_at": 1}).sort("created_at", -1).to_list(200)
    audits = await db.audits.find({"client_id": {"$nin": [None, ""]}}, {"_id": 0, "client_id": 1, "created_at": 1}).sort("created_at", -1).to_list(200)
    usage = sorted(projs + audits, key=lambda r: r.get("created_at") or "", reverse=True)
    ordered_ids = list(dict.fromkeys(r["client_id"] for r in usage))
    docs = await db.clients.find({"id": {"$in": ordered_ids}}, {"_id": 0}).to_list(None)
    by_id = {d["id"]: d for d in docs}
    return [by_id[cid] for cid in ordered_ids if cid in by_id][:limit]


def _dup_error(kind: str, dup: dict, data, prefix: str) -> HTTPException:
    if _norm(dup.get("name")) == _norm(data.name):
        field, val = "name", dup.get("name")
    elif _digits(dup.get("phone")) == _digits(data.phone):
        field, val = "phone", dup.get("phone")
    else:
        field, val = "email", dup.get("email")
    return HTTPException(409, {
        "message": f"{prefix} {kind} with this {field} '{val}' already exists: {dup.get('name')}.",
        "field": field,
        "duplicate": {k: dup.get(k, "") for k in ("id", "name", "phone", "email", "company", "firm")},
    })


def _norm(s: Optional[str]) -> str:
    """Normalise a string for duplicate comparison (trim, lowercase, collapse spaces)."""
    return " ".join((s or "").strip().lower().split())


def _digits(s: Optional[str]) -> str:
    """Keep only digits, ignoring country code — '+91 98765-43210' matches '9876543210'."""
    d = "".join(ch for ch in (s or "") if ch.isdigit())
    return d[-10:] if len(d) > 10 else d


async def _find_duplicate_contact(
    collection,
    name: Optional[str],
    phone: Optional[str],
    email: Optional[str],
    exclude_id: Optional[str] = None,
) -> Optional[dict]:
    """Return an existing row that matches by name, phone digits, or email."""
    name_n = _norm(name)
    phone_n = _digits(phone)
    email_n = _norm(email)
    if not (name_n or phone_n or email_n):
        return None
    # Fetch and compare in Python so we can do digits-only / case-insensitive match
    # without needing extra indexes. Collections are small (typically <1000 rows).
    rows = await collection.find({}, {"_id": 0}).to_list(None)
    for r in rows:
        if exclude_id and r.get("id") == exclude_id:
            continue
        if name_n and _norm(r.get("name")) == name_n:
            return r
        if phone_n and len(phone_n) >= 6 and _digits(r.get("phone")) == phone_n:
            return r
        if email_n and _norm(r.get("email")) == email_n:
            return r
    return None


@api_router.post("/clients/bulk-import")
async def bulk_import_clients(file: UploadFile = File(...)):
    if not file.filename.endswith(('.xlsx', '.xls')):
        raise HTTPException(400, "Only Excel files (.xlsx, .xls) are supported.")
    
    content = await file.read()
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    except Exception as e:
        raise HTTPException(400, f"Failed to read Excel file: {str(e)}")

    header_row_idx = None
    gstin_col = None
    name_col = None
    pos_col = None
    phone_col = None
    email_col = None
    target_ws = None
    
    for sheet in wb.worksheets:
        # Reset column trackers for each sheet
        gstin_col = None
        name_col = None
        pos_col = None
        phone_col = None
        email_col = None
        
        for r_idx, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            temp_gstin_col = None
            temp_name_col = None
            temp_pos_col = None
            temp_phone_col = None
            temp_email_col = None
            
            for c_idx, cell in enumerate(row):
                val = str(cell).strip().lower() if cell else ""
                if not val: continue
                
                if "gstin" in val:
                    temp_gstin_col = c_idx
                elif "customer name" in val or "receiver name" in val:
                    temp_name_col = c_idx
                elif "place of supply" in val:
                    temp_pos_col = c_idx
                elif "phone" in val or "mobile" in val:
                    temp_phone_col = c_idx
                elif "email" in val:
                    temp_email_col = c_idx
            
            if temp_name_col is not None and (temp_gstin_col is not None or temp_pos_col is not None):
                header_row_idx = r_idx
                gstin_col = temp_gstin_col
                name_col = temp_name_col
                pos_col = temp_pos_col
                phone_col = temp_phone_col
                email_col = temp_email_col
                target_ws = sheet
                break
                
        if target_ws is not None:
            break
            
    if target_ws is None:
        raise HTTPException(400, "Could not find required columns ('Customer Name', 'GSTIN', 'Place of supply') in any sheet of the Excel file.")
        
    ws = target_ws
        
    imported = 0
    skipped = 0
    duplicates_in_file = []
    duplicates_in_db = []
    
    seen_in_file = set()
    
    existing_clients = await db.clients.find({}).to_list(None)
    db_keys = set()
    for c in existing_clients:
        key = (
            str(c.get("name") or "").strip().lower(),
            str(c.get("phone") or "").strip().lower(),
            str(c.get("email") or "").strip().lower(),
            str(c.get("gstin") or "").strip().lower(),
            str(c.get("place_of_supply") or "").strip().lower()
        )
        db_keys.add(key)
    
    for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
        name = str(row[name_col]).strip() if name_col is not None and len(row) > name_col and row[name_col] else ""
        if not name or name.lower() == "none":
            continue
            
        gstin = str(row[gstin_col]).strip() if gstin_col is not None and len(row) > gstin_col and row[gstin_col] else ""
        if gstin.lower() == "none": gstin = ""
        
        pos = str(row[pos_col]).strip() if pos_col is not None and len(row) > pos_col and row[pos_col] else ""
        if pos.lower() == "none": pos = ""

        phone = str(row[phone_col]).strip() if phone_col is not None and len(row) > phone_col and row[phone_col] else ""
        if phone.lower() == "none": phone = ""
        
        email = str(row[email_col]).strip() if email_col is not None and len(row) > email_col and row[email_col] else ""
        if email.lower() == "none": email = ""
        
        row_key = (name.lower(), phone.lower(), email.lower(), gstin.lower(), pos.lower())
        
        if row_key in seen_in_file:
            skipped += 1
            duplicates_in_file.append({"name": name, "gstin": gstin})
            continue
            
        seen_in_file.add(row_key)
        
        if row_key in db_keys:
            skipped += 1
            duplicates_in_db.append({"name": name, "gstin": gstin})
            continue
            
        doc = {
            "name": name,
            "gstin": gstin,
            "place_of_supply": format_place_of_supply(pos, gstin),
            "pan": gstin[2:12] if len(gstin) >= 12 else "",
            "phone": phone,
            "email": email,
            "company": name,
            "address": "",
            "id": _new_id(),
            "created_at": _now()
        }
        _stamp_edit(doc)
        await db.clients.insert_one(doc)
        imported += 1
        
    return {
        "total_scanned": imported + skipped,
        "imported": imported,
        "skipped": skipped,
        "duplicates_in_file": duplicates_in_file,
        "duplicates_in_db": duplicates_in_db,
        "message": f"Scanned {imported + skipped}. Imported {imported}. Skipped {skipped} duplicates."
    }


@api_router.post("/clients", response_model=Client)
async def create_client(data: ClientIn):
    dup = await _find_duplicate_contact(db.clients, data.name, data.phone, data.email)
    if dup:
        raise _dup_error("client", dup, data, "A")
    doc = data.model_dump()
    doc["id"] = _new_id()
    doc["created_at"] = _now()
    _stamp_edit(doc)
    await db.clients.insert_one(doc.copy())
    doc.pop("_id", None)
    return doc


@api_router.put("/clients/{client_id}", response_model=Client)
async def update_client(client_id: str, data: ClientIn):
    dup = await _find_duplicate_contact(db.clients, data.name, data.phone, data.email, exclude_id=client_id)
    if dup:
        raise _dup_error("client", dup, data, "Another")
    update = data.model_dump()
    update["place_of_supply"] = format_place_of_supply(update.get("place_of_supply"), update.get("gstin"))
    _stamp_edit(update)
    result = await db.clients.find_one_and_update(
        {"id": client_id},
        {"$set": update},
        return_document=True,
        projection={"_id": 0},
    )
    if not result:
        raise HTTPException(404, "Client not found")
    # Keep cached client_name in projects in sync
    await db.projects.update_many(
        {"client_id": client_id}, {"$set": {"client_name": data.name}}
    )
    return result


@api_router.delete("/clients/{client_id}")
async def delete_client(client_id: str):
    res = await db.clients.delete_one({"id": client_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Client not found")
    await db.projects.update_many(
        {"client_id": client_id},
        {"$set": {"client_id": None, "client_name": ""}},
    )
    return {"ok": True}


# ---------------------- ARCHITECTS ----------------------
@api_router.get("/architects", response_model=List[Architect])
async def list_architects():
    items = await db.architects.find({}, {"_id": 0}).sort("created_at", -1).to_list(None)
    return items

class PaginatedArchitects(BaseModel):
    data: List[Architect]
    total: int

@api_router.get("/architects/paginated", response_model=PaginatedArchitects)
async def list_architects_paginated(
    page: int = 1, 
    limit: int = 25, 
    q: Optional[str] = None
):
    skip = (page - 1) * limit
    query: dict = {}
    
    if q:
        s = q.strip()
        query["$or"] = [
            {"name": {"$regex": s, "$options": "i"}},
            {"firm": {"$regex": s, "$options": "i"}},
            {"phone": {"$regex": s, "$options": "i"}},
            {"email": {"$regex": s, "$options": "i"}},
            {"address": {"$regex": s, "$options": "i"}},
            {"gstin": {"$regex": s, "$options": "i"}},
            {"pan": {"$regex": s, "$options": "i"}},
            {"place_of_supply": {"$regex": s, "$options": "i"}}
        ]
        
    total = await db.architects.count_documents(query)
    items = await db.architects.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit).to_list(limit)
    
    return {"data": items, "total": total}


@api_router.get("/architects/{architect_id}")
async def get_architect_detail(architect_id: str):
    architect = await db.architects.find_one({"id": architect_id}, {"_id": 0})
    if not architect:
        raise HTTPException(404, "Architect not found")
    projects = await db.projects.find({"architect_id": architect_id}, {"_id": 0}).sort("created_at", -1).to_list(5000)
    await _enrich_projects_batch(projects)
    # Audits linked to any client that this architect worked with. Audits don't
    # store an architect_id directly, so we bridge via projects.client_id.
    client_ids = [p.get("client_id") for p in projects if p.get("client_id")]
    audits = []
    if client_ids:
        audits = await db.audits.find(
            {"client_id": {"$in": list(set(client_ids))}, "archived": {"$ne": True}}, {"_id": 0}
        ).sort("created_at", -1).to_list(2000)
        for a in audits:
            a["outstanding_amount"] = round((a.get("total_amount") or 0) - (a.get("received_amount") or 0), 2)
    documents = await db.documents.find(
        {"architect_id": architect_id, "archived": {"$ne": True}}, {"_id": 0}
    ).sort("created_at", -1).to_list(2000)
    for d in documents:
        await _enrich_document(d)
        # client_name already enriched on write; architect_name fill so card is self-contained
        d.setdefault("architect_name", architect.get("name", ""))
    total_quoted = sum(p.get("quoted_amount", 0) for p in projects) + sum(a.get("total_amount", 0) for a in audits)
    total_received = sum(p.get("received_amount", 0) for p in projects) + sum(a.get("received_amount", 0) for a in audits)
    total_outstanding = round(total_quoted - total_received, 2)
    outstanding_count = (
        sum(1 for p in projects if p.get("status") != "Settled")
        + sum(1 for a in audits if a.get("status") != "Settled")
    )
    settled_count = (
        sum(1 for p in projects if p.get("status") == "Settled")
        + sum(1 for a in audits if a.get("status") == "Settled")
    )

    # Reverse map: unique clients this architect has brought work from
    # (projects linked directly; audits bridged via client_id of those projects)
    all_client_ids = list(dict.fromkeys(
        [p.get("client_id") for p in projects if p.get("client_id")]
        + [a.get("client_id") for a in audits if a.get("client_id")]
    ))
    linked_clients = []
    if all_client_ids:
        client_docs = await db.clients.find({"id": {"$in": all_client_ids}}, {"_id": 0}).to_list(500)
        client_map = {cd["id"]: cd for cd in client_docs if cd.get("id")}
        for cid in all_client_ids:
            cdoc = client_map.get(cid)
            c_projects = [p for p in projects if p.get("client_id") == cid]
            c_audits = [a for a in audits if a.get("client_id") == cid]
            quoted = sum(p.get("quoted_amount", 0) for p in c_projects) + sum(a.get("total_amount", 0) for a in c_audits)
            received = sum(p.get("received_amount", 0) for p in c_projects) + sum(a.get("received_amount", 0) for a in c_audits)
            linked_clients.append({
                "id": cid,
                "name": (cdoc or {}).get("name", "—"),
                "phone": (cdoc or {}).get("phone", ""),
                "email": (cdoc or {}).get("email", ""),
                "company": (cdoc or {}).get("company", ""),
                "project_count": len(c_projects),
                "audit_count": len(c_audits),
                "quoted_total": round(quoted, 2),
                "received_total": round(received, 2),
                "outstanding_total": round(quoted - received, 2),
            })
        linked_clients.sort(key=lambda x: (x["name"] or "").lower())

    return {
        "architect": architect,
        "projects": projects,
        "audits": audits,
        "documents": documents,
        "clients": linked_clients,
        "stats": {
            "total_projects": len(projects),
            "total_audits": len(audits),
            "total_documents": len(documents),
            "total_quoted": round(total_quoted, 2),
            "total_received": round(total_received, 2),
            "total_outstanding": total_outstanding,
            "outstanding_count": outstanding_count,
            "settled_count": settled_count,
        },
    }

async def _build_contact_ledger_xlsx(contact: dict, kind: str, projects: list, audits: list, invoices: list, payments: list, audit_payments: list):
    """Two-sheet ledger: Work Items (projects/audits with quoted/received/outstanding) + Transactions (invoices vs payments)."""
    project_map = {p["id"]: p for p in projects}
    audit_map = {a["id"]: a for a in audits}

    def _proj_label(pid):
        p = project_map.get(pid)
        return (p.get("job_no") or p.get("project_code") or p.get("name") or "") if p else ""

    transactions = []
    for inv in invoices:
        amts = _compute_invoice_amounts(inv)
        kind_lbl = "Tax Invoice" if inv.get("type") == "tax" else "Proforma Invoice"
        transactions.append({
            "date": inv.get("invoice_date") or (inv.get("created_at") or "")[:10],
            "type": kind_lbl,
            "ref_no": inv.get("invoice_no", ""),
            "project": _proj_label(inv.get("project_id")),
            "particulars": f"{kind_lbl} {inv.get('invoice_no', '')}",
            "debit": amts["payable"] if inv.get("type") == "tax" else 0.0,
            "credit": 0.0,
        })
    for pay in payments:
        transactions.append({
            "date": pay.get("payment_date") or (pay.get("created_at") or "")[:10],
            "type": "Payment",
            "ref_no": pay.get("invoice_no", "") or pay.get("reference", "") or "",
            "project": _proj_label(pay.get("project_id")),
            "particulars": pay.get("notes") or pay.get("mode") or "Payment Received",
            "debit": 0.0,
            "credit": float(pay.get("amount", 0) or 0),
        })
    for pay in audit_payments:
        a = audit_map.get(pay.get("audit_id")) or {}
        transactions.append({
            "date": pay.get("payment_date") or (pay.get("created_at") or "")[:10],
            "type": "Audit Payment",
            "ref_no": pay.get("reference", "") or "",
            "project": a.get("audit_code") or a.get("audit_offer") or a.get("address") or "",
            "particulars": pay.get("notes") or pay.get("mode") or "Audit payment received",
            "debit": 0.0,
            "credit": float(pay.get("amount", 0) or 0),
        })
    transactions.sort(key=lambda x: x["date"] or "")

    wb = openpyxl.Workbook()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="061A11")
    title_font = Font(bold=True, size=14)
    bold = Font(bold=True)

    def _autosize(ws):
        for col_idx, col in enumerate(ws.columns, 1):
            max_len = max((len(str(c.value)) for c in col if c.value is not None), default=10)
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = min(max_len + 2, 45)

    def _header(ws, row, headers):
        ws.append(headers)
        for col in range(1, len(headers) + 1):
            cell = ws.cell(row=row, column=col)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

    org = contact.get("company") if kind == "client" else contact.get("firm")
    label = "Client" if kind == "client" else "Architect"

    # ── Sheet 1: Work Items ──
    ws = wb.active
    ws.title = "Work Items"
    ws.append([f"{label} Statement: {contact.get('name', '')}"]); ws.cell(row=1, column=1).font = title_font
    ws.append([f"{org or ''}"])
    ws.append([f"Contact: {contact.get('phone', '') or '-'} | {contact.get('email', '') or '-'}"])
    ws.append([f"GSTIN: {contact.get('gstin') or 'N/A'}  |  Generated: {_now()[:10]}"])
    ws.append([])
    other_lbl = "Architect" if kind == "client" else "Client"
    _header(ws, 6, ["Job No", "Type", "Name", other_lbl, "Site Location", "Quoted (INR)", "Received (INR)", "Outstanding (INR)", "Status"])
    tq = tr = to = 0.0
    for p in projects:
        q = float(p.get("quoted_amount", 0) or 0); r = float(p.get("received_amount", 0) or 0); o = float(p.get("outstanding_amount", q - r) or 0)
        tq += q; tr += r; to += o
        ws.append([p.get("job_no") or p.get("project_code") or "", "Project", p.get("name") or "",
                   (p.get("architect_name") if kind == "client" else p.get("client_name")) or "",
                   p.get("site_location") or "", round(q, 2), round(r, 2), round(o, 2), p.get("status") or ""])
    for a in audits:
        q = float(a.get("total_amount", 0) or 0); r = float(a.get("received_amount", 0) or 0); o = round(q - r, 2)
        tq += q; tr += r; to += o
        ws.append([a.get("audit_code") or a.get("audit_offer") or "", "Audit", a.get("address") or "",
                   (a.get("architect_name") if kind == "client" else a.get("client_name")) or "",
                   a.get("address") or "", round(q, 2), round(r, 2), round(o, 2), a.get("status") or ""])
    ws.append([])
    ws.append(["", "", "", "", "TOTALS:", round(tq, 2), round(tr, 2), round(to, 2), ""])
    for col in range(5, 9):
        ws.cell(row=ws.max_row, column=col).font = bold
    _autosize(ws)

    # ── Sheet 2: Transactions ──
    ws2 = wb.create_sheet("Transactions")
    ws2.append([f"Ledger Account: {contact.get('name', '')}"]); ws2.cell(row=1, column=1).font = title_font
    ws2.append([f"Contact: {contact.get('phone', '') or '-'} | {contact.get('email', '') or '-'}"])
    ws2.append([f"GSTIN: {contact.get('gstin') or 'N/A'}"])
    ws2.append([])
    _header(ws2, 5, ["Date", "Type", "Reference No", "Job / Project", "Particulars", "Debit (INR)", "Credit (INR)", "Balance (INR)"])
    running = td = tc = 0.0
    for t in transactions:
        running += t["debit"] - t["credit"]; td += t["debit"]; tc += t["credit"]
        ws2.append([t["date"], t["type"], t["ref_no"], t["project"], t["particulars"],
                    round(t["debit"], 2) if t["debit"] else "", round(t["credit"], 2) if t["credit"] else "", round(running, 2)])
    ws2.append([])
    ws2.append(["", "", "", "", "TOTALS:", round(td, 2), round(tc, 2), round(running, 2)])
    for col in range(5, 9):
        ws2.cell(row=ws2.max_row, column=col).font = bold
    _autosize(ws2)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    import re as _re
    safe_name = _re.sub(r'[^A-Za-z0-9_]', '_', contact.get('name', label))
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Ledger_{safe_name}.xlsx"'},
    )


@api_router.get("/clients/{client_id}/ledger/export")
async def export_client_ledger(client_id: str):
    _deny_engineer()
    client = await db.clients.find_one({"id": client_id}, {"_id": 0})
    if not client:
        raise HTTPException(404, "Client not found")
    projects = await db.projects.find({"client_id": client_id}, {"_id": 0}).sort("created_at", -1).to_list(None)
    await _enrich_projects_batch(projects)
    audits = await db.audits.find({"client_id": client_id, "archived": {"$ne": True}}, {"_id": 0}).sort("created_at", -1).to_list(None)
    project_ids = [p["id"] for p in projects]
    audit_ids = [a["id"] for a in audits]
    invoices = await db.invoices.find({"$or": [{"client_id": client_id}, {"project_id": {"$in": project_ids}}, {"items.project_links.project_id": {"$in": project_ids}}]}, {"_id": 0}).to_list(None)
    payments = await db.payments.find({"project_id": {"$in": project_ids}}, {"_id": 0}).to_list(None)
    audit_payments = await db.audit_payments.find({"audit_id": {"$in": audit_ids}}, {"_id": 0}).to_list(None) if audit_ids else []
    return await _build_contact_ledger_xlsx(client, "client", projects, audits, invoices, payments, audit_payments)


@api_router.get("/architects/{architect_id}/ledger/export")
async def export_architect_ledger(architect_id: str):
    _deny_engineer()
    architect = await db.architects.find_one({"id": architect_id}, {"_id": 0})
    if not architect:
        raise HTTPException(404, "Architect not found")
    projects = await db.projects.find({"architect_id": architect_id}, {"_id": 0}).sort("created_at", -1).to_list(None)
    await _enrich_projects_batch(projects)
    client_ids = list({p.get("client_id") for p in projects if p.get("client_id")})
    audits = await db.audits.find({"client_id": {"$in": client_ids}, "archived": {"$ne": True}}, {"_id": 0}).sort("created_at", -1).to_list(None) if client_ids else []
    for a in audits:
        if a.get("client_id") and not a.get("client_name"):
            c = await db.clients.find_one({"id": a["client_id"]}, {"_id": 0, "name": 1})
            a["client_name"] = c.get("name") if c else ""
    project_ids = [p["id"] for p in projects]
    audit_ids = [a["id"] for a in audits]
    invoices = await db.invoices.find({"$or": [{"client_id": architect_id}, {"project_id": {"$in": project_ids}}, {"items.project_links.project_id": {"$in": project_ids}}]}, {"_id": 0}).to_list(None)
    payments = await db.payments.find({"project_id": {"$in": project_ids}}, {"_id": 0}).to_list(None)
    audit_payments = await db.audit_payments.find({"audit_id": {"$in": audit_ids}}, {"_id": 0}).to_list(None) if audit_ids else []
    return await _build_contact_ledger_xlsx(architect, "architect", projects, audits, invoices, payments, audit_payments)

async def _client_site_visits(client_doc: dict, projects: list, audits: list) -> list:
    """Site visits linked to a client directly or through its projects / audits."""
    import re
    ors: list = []
    project_ids = [p["id"] for p in projects if p.get("id")]
    if project_ids:
        ors.append({"project_id": {"$in": project_ids}})
    job_keys = set()
    for p in projects:
        for k in ("job_no", "project_code"):
            v = str(p.get(k) or "").strip()
            if v:
                job_keys.add(v)
    for a in audits:
        v = str(a.get("audit_code") or "").strip()
        if v:
            job_keys.add(v)
    for v in job_keys:
        ors.append({"job_no": {"$regex": "^\\s*" + re.escape(v) + "\\s*$", "$options": "i"}})
    for k in ("name", "company"):
        v = str(client_doc.get(k) or "").strip()
        if v:
            ors.append({"customer": {"$regex": "^\\s*" + re.escape(v) + "\\s*$", "$options": "i"}})
    if not ors:
        return []
    rows = await db.site_visits.find(
        {"$or": ors},
        {"_id": 0, "photos": 0, "engineer_signature": 0, "site_person_signature": 0, "checklist": 0},
    ).sort("created_at", -1).to_list(1000)
    for r in rows:
        await _enrich_site_visit(r)
    rows.sort(key=lambda r: (r.get("visit_date") or r.get("created_at") or ""), reverse=True)
    return rows


@api_router.get("/clients/{client_id}")
async def get_client_detail(client_id: str):
    client_doc = await db.clients.find_one({"id": client_id}, {"_id": 0})
    if not client_doc:
        raise HTTPException(404, "Client not found")
    projects = await db.projects.find({"client_id": client_id}, {"_id": 0}).sort("created_at", -1).to_list(5000)
    await _enrich_projects_batch(projects)
    # Audits linked to this client (native client_id link on the audit)
    audits = await db.audits.find(
        {"client_id": client_id, "archived": {"$ne": True}}, {"_id": 0}
    ).sort("created_at", -1).to_list(2000)
    for a in audits:
        a["outstanding_amount"] = round((a.get("total_amount") or 0) - (a.get("received_amount") or 0), 2)
    documents = await db.documents.find(
        {"client_id": client_id, "archived": {"$ne": True}}, {"_id": 0}
    ).sort("created_at", -1).to_list(2000)
    for d in documents:
        await _enrich_document(d)
        d.setdefault("client_name", client_doc.get("name", ""))
    # Site visits for this client. Visits carry no client_id, so link them
    # through the client's projects (project_id), through a job / project /
    # audit number typed on the visit (job_no), or by the customer name.
    site_visits = await _client_site_visits(client_doc, projects, audits)
    total_quoted = sum(p.get("quoted_amount", 0) for p in projects) + sum(a.get("total_amount", 0) for a in audits)
    total_received = sum(p.get("received_amount", 0) for p in projects) + sum(a.get("received_amount", 0) for a in audits)
    total_outstanding = round(total_quoted - total_received, 2)
    outstanding_count = (
        sum(1 for p in projects if p.get("status") != "Settled")
        + sum(1 for a in audits if a.get("status") != "Settled")
    )
    settled_count = (
        sum(1 for p in projects if p.get("status") == "Settled")
        + sum(1 for a in audits if a.get("status") == "Settled")
    )

    # Unique architects who worked on this client's projects / audits
    arch_ids = []
    for p in projects:
        if p.get("architect_id"):
            arch_ids.append(p["architect_id"])
    for a in audits:
        if a.get("architect_id"):
            arch_ids.append(a["architect_id"])
    uniq_arch_ids = list(dict.fromkeys(arch_ids))
    linked_architects = []
    if uniq_arch_ids:
        arch_docs = await db.architects.find({"id": {"$in": uniq_arch_ids}}, {"_id": 0}).to_list(500)
        arch_map = {a["id"]: a for a in arch_docs if a.get("id")}
        for aid in uniq_arch_ids:
            arch = arch_map.get(aid)
            proj_cnt = sum(1 for p in projects if p.get("architect_id") == aid)
            aud_cnt = sum(1 for a in audits if a.get("architect_id") == aid)
            linked_architects.append({
                "id": aid,
                "name": (arch or {}).get("name", "—"),
                "phone": (arch or {}).get("phone", ""),
                "email": (arch or {}).get("email", ""),
                "company": (arch or {}).get("company", ""),
                "project_count": proj_cnt,
                "audit_count": aud_cnt,
            })
        linked_architects.sort(key=lambda x: (x["name"] or "").lower())

    return {
        "client": client_doc,
        "projects": projects,
        "audits": audits,
        "documents": documents,
        "architects": linked_architects,
        "site_visits": site_visits,
        "stats": {
            "total_projects": len(projects),
            "total_audits": len(audits),
            "total_documents": len(documents),
            "total_quoted": round(total_quoted, 2),
            "total_received": round(total_received, 2),
            "total_outstanding": total_outstanding,
            "outstanding_count": outstanding_count,
            "settled_count": settled_count,
        },
    }


@api_router.post("/architects", response_model=Architect)
async def create_architect(data: ArchitectIn):
    dup = await _find_duplicate_contact(db.architects, data.name, data.phone, data.email)
    if dup:
        raise _dup_error("architect", dup, data, "An")
    doc = data.model_dump()
    doc["id"] = _new_id()
    doc["created_at"] = _now()
    _stamp_edit(doc)
    await db.architects.insert_one(doc.copy())
    doc.pop("_id", None)
    return doc


@api_router.put("/architects/{architect_id}", response_model=Architect)
async def update_architect(architect_id: str, data: ArchitectIn):
    dup = await _find_duplicate_contact(db.architects, data.name, data.phone, data.email, exclude_id=architect_id)
    if dup:
        raise _dup_error("architect", dup, data, "Another")
    update = data.model_dump()
    _stamp_edit(update)
    result = await db.architects.find_one_and_update(
        {"id": architect_id},
        {"$set": update},
        return_document=True,
        projection={"_id": 0},
    )
    if not result:
        raise HTTPException(404, "Architect not found")
    await db.projects.update_many(
        {"architect_id": architect_id}, {"$set": {"architect_name": data.name}}
    )
    return result


@api_router.delete("/architects/{architect_id}")
async def delete_architect(architect_id: str):
    res = await db.architects.delete_one({"id": architect_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Architect not found")
    await db.projects.update_many(
        {"architect_id": architect_id},
        {"$set": {"architect_id": None, "architect_name": ""}},
    )
    return {"ok": True}


def _deny_engineer():
    """Raise 403 if the calling user is an engineer or draftsman. Used to lock financial /
    accounting endpoints (payments, audits, monthly revenue, etc.) so these roles
    can never read amounts."""
    user = get_current_user_safe()
    if user and user.get("role") in ("engineer", "draftsman"):
        raise HTTPException(status_code=403, detail="Engineers/Draftsmen are not allowed to view financial data")


def _require_admin():
    """Raise 403 unless the calling user is an admin. Used to gate destructive
    or counter-resetting endpoints (e.g. editing the Audit Offer numbering series)."""
    user = get_current_user_safe()
    if not user or user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")


# ---------------------- PROJECTS ----------------------
def _strip_financials_for_engineer(items):
    """If the caller is an engineer or draftsman, blank out money fields on project payload(s).
    These roles should never see quoted/received/outstanding amounts or payments.
    Accepts a single dict or a list and mutates in place."""
    user = get_current_user_safe()
    if not user or user.get("role") not in ("engineer", "draftsman"):
        return items
    blanked = ["quoted_amount", "received_amount", "outstanding_amount"]
    targets = items if isinstance(items, list) else [items]
    for t in targets:
        if not isinstance(t, dict):
            continue
        for k in blanked:
            if k in t:
                t[k] = None
        # Status (Outstanding / Settled) is derived from money, so hide it too.
        if "status" in t:
            t["status"] = ""
    return items


@api_router.get("/projects", response_model=List[Project])
async def list_projects(search: Optional[str] = None, include_archived: bool = False, archived_only: bool = False):
    query = {}
    if archived_only:
        query["archived"] = True
    elif not include_archived:
        query["archived"] = {"$ne": True}
    # NOTE: Engineers can browse all projects (read-only). This makes the
    # "Linked Project" picker on the New Site Visit form work even when no
    # explicit per-engineer assignment exists yet. RBAC is still enforced on
    # write endpoints (admins manage projects; engineers only create visits).
    if search:
        s = search.strip()
        client_ids = [c["id"] for c in await db.clients.find({"name": {"$regex": s, "$options": "i"}}, {"id": 1}).to_list(None)]
        arch_ids = [a["id"] for a in await db.architects.find({"name": {"$regex": s, "$options": "i"}}, {"id": 1}).to_list(None)]
        
        or_conds = [
            {"project_code": {"$regex": s, "$options": "i"}},
            {"job_no": {"$regex": s, "$options": "i"}},
            {"name": {"$regex": s, "$options": "i"}},
            {"site_location": {"$regex": s, "$options": "i"}},
        ]
        if client_ids:
            or_conds.append({"client_id": {"$in": client_ids}})
        if arch_ids:
            or_conds.append({"architect_id": {"$in": arch_ids}})
            
        query["$or"] = or_conds
    items = await db.projects.find(query, {"_id": 0}).sort("created_at", -1).to_list(5000)
    await _enrich_projects_batch(items)
    return _strip_financials_for_engineer(items)


@api_router.get("/projects/paginated", response_model=PaginatedProjects)
async def list_projects_paginated(
    page: int = 1, 
    limit: int = 25, 
    q: Optional[str] = None, 
    include_archived: bool = False, 
    archived_only: bool = False
):
    skip = (page - 1) * limit
    query = {}
    if archived_only:
        query["archived"] = True
    elif not include_archived:
        query["archived"] = {"$ne": True}
        
    if q:
        s = q.strip()
        client_ids = [c["id"] for c in await db.clients.find({"name": {"$regex": s, "$options": "i"}}, {"id": 1}).to_list(None)]
        arch_ids = [a["id"] for a in await db.architects.find({"name": {"$regex": s, "$options": "i"}}, {"id": 1}).to_list(None)]
        
        or_conds = [
            {"project_code": {"$regex": s, "$options": "i"}},
            {"job_no": {"$regex": s, "$options": "i"}},
            {"name": {"$regex": s, "$options": "i"}},
            {"site_location": {"$regex": s, "$options": "i"}},
        ]
        if client_ids:
            or_conds.append({"client_id": {"$in": client_ids}})
        if arch_ids:
            or_conds.append({"architect_id": {"$in": arch_ids}})
            
        query["$or"] = or_conds
        
    total = await db.projects.count_documents(query)
    items = await db.projects.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit).to_list(limit)
    await _enrich_projects_batch(items)
    items = _strip_financials_for_engineer(items)
    
    return {"data": items, "total": total}

@api_router.get("/projects/{project_id}", response_model=Project)
async def get_project(project_id: str):
    p = await db.projects.find_one({"id": project_id}, {"_id": 0})
    if not p:
        raise HTTPException(404, "Project not found")
    await _enrich_project(p)
    return _strip_financials_for_engineer(p)


@api_router.post("/projects", response_model=Project)
async def create_project(data: ProjectIn):
    doc = data.model_dump()
    doc["id"] = _new_id()
    doc["project_code"] = await _next_project_code()
    doc["received_amount"] = 0.0
    doc["created_at"] = _now()
    _stamp_edit(doc)
    await _enrich_project(doc)
    await db.projects.insert_one(doc.copy())
    await _log_activity(
        doc["id"], doc["project_code"], "PROJECT CREATED",
        f"Name: {doc.get('name', '')} | Client: {doc.get('client_name', '-')} | Architect: {doc.get('architect_name', '-')} | Quoted: {doc.get('quoted_amount', 0)}",
    )
    doc.pop("_id", None)
    return doc


@api_router.put("/projects/{project_id}", response_model=Project)
async def update_project(project_id: str, data: ProjectIn):
    existing = await db.projects.find_one({"id": project_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Project not found")
    old_name = existing.get("name", "")
    old_quoted = existing.get("quoted_amount", 0)
    update = data.model_dump()
    existing.update(update)
    _stamp_edit(existing)
    await _enrich_project(existing)
    await db.projects.update_one({"id": project_id}, {"$set": existing})
    await _log_activity(
        project_id, existing.get("project_code", ""), "PROJECT UPDATED",
        f"Name: '{old_name}' -> '{existing.get('name', '')}' | Quoted: {old_quoted} -> {existing.get('quoted_amount', 0)}",
    )
    existing.pop("_id", None)
    return existing


@api_router.delete("/projects/{project_id}")
async def delete_project(project_id: str):
    res = await db.projects.delete_one({"id": project_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Project not found")
    await db.payments.delete_many({"project_id": project_id})
    await db.quote_revisions.delete_many({"project_id": project_id})
    await db.activity_log.delete_many({"project_id": project_id})
    return {"ok": True}


@api_router.post("/projects/{project_id}/archive")
async def archive_project(project_id: str):
    res = await db.projects.update_one({"id": project_id}, {"$set": {"archived": True}})
    if res.matched_count == 0:
        raise HTTPException(404, "Project not found")
    proj = await db.projects.find_one({"id": project_id}, {"_id": 0, "project_code": 1})
    await _log_activity(project_id, (proj or {}).get("project_code", ""), "PROJECT ARCHIVED", "")
    return {"ok": True, "archived": True}


@api_router.post("/projects/{project_id}/unarchive")
async def unarchive_project(project_id: str):
    res = await db.projects.update_one({"id": project_id}, {"$set": {"archived": False}})
    if res.matched_count == 0:
        raise HTTPException(404, "Project not found")
    proj = await db.projects.find_one({"id": project_id}, {"_id": 0, "project_code": 1})
    await _log_activity(project_id, (proj or {}).get("project_code", ""), "PROJECT RESTORED", "")
    return {"ok": True, "archived": False}


# ---------------------- PAYMENTS ----------------------
@api_router.get("/payments", response_model=List[Payment])
async def list_payments(project_id: Optional[str] = None):
    _deny_engineer()
    q = {"project_id": project_id} if project_id else {}
    items = await db.payments.find(q, {"_id": 0}).sort("payment_date", -1).to_list(5000)
    for p in items:
        if "taxable_amount" not in p or p["taxable_amount"] is None:
            p["taxable_amount"] = p["amount"]
    return items


@api_router.post("/payments", response_model=Payment)
async def create_payment(data: PaymentIn):
    project = await db.projects.find_one({"id": data.project_id}, {"_id": 0})
    if not project:
        raise HTTPException(404, "Project not found")
    if data.amount <= 0:
        raise HTTPException(400, "Amount must be > 0")
    tax_amt = float(data.taxable_amount) if data.taxable_amount is not None else float(data.amount)
    doc = {
        "id": _new_id(),
        "project_id": data.project_id,
        "project_code": project.get("project_code", ""),
        "amount": float(data.amount),
        "taxable_amount": tax_amt,
        "payment_date": data.payment_date or _now(),
        "notes": data.notes or "",
        "created_at": _now(),
    }
    _stamp_edit(doc)
    await db.payments.insert_one(doc.copy())
    
    # Recalculate project totals
    await _recalculate_project_received(data.project_id)
    
    await _log_activity(
        data.project_id, project.get("project_code", ""),
        "PAYMENT ADDED",
        f"Amount: ₹ {tax_amt:,.2f} | Note: {data.notes or '-'}",
    )
    doc.pop("_id", None)
    return doc


class PaymentUpdate(BaseModel):
    amount: Optional[float] = None
    payment_date: Optional[str] = None
    notes: Optional[str] = None
    taxable_amount: Optional[float] = None


@api_router.put("/payments/{payment_id}", response_model=Payment)
async def update_payment(payment_id: str, data: PaymentUpdate):
    pay = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(404, "Payment not found")
    if pay.get("invoice_no") or pay.get("receipt_ref"):
        raise HTTPException(400, "This payment mirrors an invoice/receipt — edit it from there")
    fields = {}
    if data.amount is not None:
        if data.amount <= 0:
            raise HTTPException(400, "Amount must be > 0")
        fields["amount"] = float(data.amount)
        fields["taxable_amount"] = float(data.taxable_amount) if data.taxable_amount is not None else float(data.amount)
    elif data.taxable_amount is not None:
        fields["taxable_amount"] = float(data.taxable_amount)
    if data.payment_date:
        fields["payment_date"] = data.payment_date
    if data.notes is not None:
        fields["notes"] = data.notes
    if not fields:
        return pay
    _stamp_edit(fields)
    s = _current_user_stamp()
    history_entry = {
        "at": _now(), "by_user_id": s["user_id"], "by_username": s.get("username", ""),
        "old_amount": float(pay.get("taxable_amount") if pay.get("taxable_amount") is not None else pay.get("amount", 0)),
        "new_amount": float(fields.get("taxable_amount", pay.get("taxable_amount") if pay.get("taxable_amount") is not None else pay.get("amount", 0))),
        "old_date": pay.get("payment_date"), "new_date": fields.get("payment_date", pay.get("payment_date")),
        "old_notes": pay.get("notes") or "", "new_notes": fields.get("notes", pay.get("notes") or ""),
    }
    await db.payments.update_one({"id": payment_id}, {"$set": fields, "$push": {"edit_history": history_entry}})
    await _recalculate_project_received(pay["project_id"])
    project = await db.projects.find_one({"id": pay["project_id"]}, {"_id": 0, "project_code": 1})
    old_amt = pay.get("taxable_amount") if pay.get("taxable_amount") is not None else pay.get("amount", 0)
    new_amt = fields.get("taxable_amount", old_amt)
    await _log_activity(
        pay["project_id"], (project or {}).get("project_code", ""),
        "PAYMENT EDITED",
        f"Amount: ₹ {float(old_amt):,.2f} → ₹ {float(new_amt):,.2f} | Note: {fields.get('notes', pay.get('notes') or '-')}",
    )
    return await db.payments.find_one({"id": payment_id}, {"_id": 0})


@api_router.delete("/payments/{payment_id}")
async def delete_payment(payment_id: str):
    pay = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(404, "Payment not found")
    await db.payments.delete_one({"id": payment_id})
    # Recompute project totals
    project = await db.projects.find_one({"id": pay["project_id"]}, {"_id": 0})
    if project:
        await _recalculate_project_received(pay["project_id"])
        tax_amt = pay.get("taxable_amount") if pay.get("taxable_amount") is not None else pay.get("amount", 0)
        await _log_activity(
            pay["project_id"], project.get("project_code", ""),
            "PAYMENT DELETED",
            f"Amount: ₹ {float(tax_amt):,.2f} | Note: {pay.get('notes', '-')}",
        )
        
    if pay.get("invoice_no"):
        invoice = await db.invoices.find_one({"invoice_no": pay["invoice_no"]})
        if invoice:
            await db.invoices.delete_one({"id": invoice["id"]})
            import re
            invoice_type = invoice.get("type", "tax_invoice")
            match = re.search(r'(\d+)$', pay["invoice_no"])
            if match:
                seq = int(match.group(1))
                counter_id = "proforma" if invoice_type == "proforma" else "tax_invoice"
                counter = await db.counters.find_one({"_id": counter_id})
                if counter and counter.get("seq") == seq:
                    await db.counters.update_one({"_id": counter_id}, {"$inc": {"seq": -1}})

    return {"ok": True}


# ---------------------- QUOTE REVISIONS ----------------------
class QuoteRevisionIn(BaseModel):
    new_amount: float
    reason: Optional[str] = ""


@api_router.get("/projects/{project_id}/revisions")
async def list_revisions(project_id: str):
    _deny_engineer()
    items = await db.quote_revisions.find({"project_id": project_id}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items


@api_router.post("/projects/{project_id}/revise-quote")
async def revise_quote(project_id: str, data: QuoteRevisionIn):
    project = await db.projects.find_one({"id": project_id}, {"_id": 0})
    if not project:
        raise HTTPException(404, "Project not found")
    old_amount = float(project.get("quoted_amount", 0) or 0)
    new_amount = float(data.new_amount)
    if new_amount < 0:
        raise HTTPException(400, "Amount must be >= 0")
    rev = {
        "id": _new_id(),
        "project_id": project_id,
        "project_code": project.get("project_code", ""),
        "old_amount": old_amount,
        "new_amount": new_amount,
        "reason": data.reason or "",
        "created_at": _now(),
    }
    await db.quote_revisions.insert_one(rev.copy())
    # Update project quoted amount, re-enrich
    project["quoted_amount"] = new_amount
    await _enrich_project(project)
    await db.projects.update_one(
        {"id": project_id},
        {"$set": {
            "quoted_amount": new_amount,
            "outstanding_amount": project["outstanding_amount"],
            "status": project["status"],
        }},
    )
    await _log_activity(
        project_id, project.get("project_code", ""),
        "QUOTE REVISED",
        f"Old: ₹ {old_amount:,.2f} -> New: ₹ {new_amount:,.2f} | Reason: {data.reason or '-'}",
    )
    rev.pop("_id", None)
    return rev


# ---------------------- ACTIVITY LOG ----------------------
def _current_user_stamp() -> dict:
    """Returns user_id + username from the current request, or empty placeholders for system."""
    try:
        u = auth_module.get_current_user_safe()
    except Exception:
        u = None
    if u and u.get("id") and u["id"] != "anonymous":
        return {
            "user_id": u["id"],
            "username": u.get("username", ""),
        }
    return {"user_id": None, "username": "system"}


def _stamp_edit(doc: dict) -> dict:
    """Add last_edited_by + last_edited_at to a document. Mutates and returns it."""
    s = _current_user_stamp()
    doc["last_edited_by_user_id"] = s["user_id"]
    doc["last_edited_by_username"] = s["username"]
    doc["last_edited_at"] = _now().isoformat() if hasattr(_now(), "isoformat") else _now()
    return doc


async def _log_activity(project_id: str, project_code: str, action: str, detail: str = ""):
    try:
        s = _current_user_stamp()
        await db.activity_log.insert_one({
            "id": _new_id(),
            "project_id": project_id,
            "project_code": project_code,
            "action": action,
            "detail": detail,
            "user_id": s["user_id"],
            "username": s["username"],
            "created_at": _now(),
        })
    except Exception as e:
        logger.error(f"activity log error: {e}")


@api_router.get("/projects/{project_id}/activity")
async def list_activity(project_id: str):
    items = await db.activity_log.find({"project_id": project_id}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items


# ---------------------- PER-PROJECT EXCEL EXPORT ----------------------
@api_router.get("/projects/{project_id}/export")
async def export_project_excel(project_id: str):
    project = await db.projects.find_one({"id": project_id}, {"_id": 0})
    if not project:
        raise HTTPException(404, "Project not found")
    await _enrich_project(project)
    payments = await db.payments.find({"project_id": project_id}, {"_id": 0}).sort("payment_date", 1).to_list(5000)
    revisions = await db.quote_revisions.find({"project_id": project_id}, {"_id": 0}).sort("created_at", 1).to_list(5000)
    activity = await db.activity_log.find({"project_id": project_id}, {"_id": 0}).sort("created_at", 1).to_list(5000)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Project Info"
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="061A11")

    info_rows = [
        ("Project ID", project.get("project_code", "")),
        ("Project Name", project.get("name", "")),
        ("Client", project.get("client_name", "")),
        ("Architect", project.get("architect_name", "")),
        ("Site Location", project.get("site_location", "")),
        ("Current Quoted (INR)", project.get("quoted_amount", 0)),
        ("Received (INR)", project.get("received_amount", 0)),
        ("Outstanding (INR)", project.get("outstanding_amount", 0)),
        ("Status", project.get("status", "")),
        ("Notes", project.get("notes", "")),
        ("Created", project.get("created_at", "")),
    ]
    for label, value in info_rows:
        ws.append([label, value])
    for r in range(1, len(info_rows) + 1):
        ws.cell(row=r, column=1).font = Font(bold=True)
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 50

    ws2 = wb.create_sheet("Payments")
    ws2.append(["#", "Date", "Amount (INR)", "Notes"])
    for col in range(1, 5):
        c = ws2.cell(row=1, column=col)
        c.font = header_font
        c.fill = header_fill
    for i, p in enumerate(payments, 1):
        tax_amt = float(p.get("taxable_amount") if p.get("taxable_amount") is not None else p.get("amount", 0))
        ws2.append([i, p.get("payment_date", ""), tax_amt, p.get("notes", "")])

    ws3 = wb.create_sheet("Quote Revisions")
    ws3.append(["#", "Old Amount (INR)", "New Amount (INR)", "Reason", "Date"])
    for col in range(1, 6):
        c = ws3.cell(row=1, column=col)
        c.font = header_font
        c.fill = header_fill
    for i, r in enumerate(revisions, 1):
        ws3.append([i, float(r.get("old_amount", 0)), float(r.get("new_amount", 0)), r.get("reason", ""), r.get("created_at", "")])

    ws4 = wb.create_sheet("Activity")
    ws4.append(["#", "Action", "Detail", "Date"])
    for col in range(1, 5):
        c = ws4.cell(row=1, column=col)
        c.font = header_font
        c.fill = header_fill
    for i, a in enumerate(activity, 1):
        ws4.append([i, a.get("action", ""), a.get("detail", ""), a.get("created_at", "")])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"project_{project.get('project_code', 'export')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------- PDF (Invoice / Receipt) ----------------------
BRAND_GREEN = colors.HexColor("#0A2E1F")
BRAND_ACCENT = colors.HexColor("#10B981")
BRAND_MUTED = colors.HexColor("#526B60")


def _format_inr(n: float, show_decimals: bool = True) -> str:
    """Format number in Indian numbering system: 1,23,45,678.00"""
    try:
        if not show_decimals:
            n = round(n)
        neg = n < 0
        n = abs(float(n))
        whole = int(n)
        frac = round(n - whole, 2)
        s = str(whole)
        if len(s) > 3:
            last3 = s[-3:]
            rest = s[:-3]
            # Group rest by 2s
            parts = []
            while len(rest) > 2:
                parts.insert(0, rest[-2:])
                rest = rest[:-2]
            if rest:
                parts.insert(0, rest)
            s = ",".join(parts) + "," + last3
        if not show_decimals:
            return ("-" if neg else "") + s
        result = f"{s}.{int(round(frac * 100)):02d}"
        return ("-" if neg else "") + result
    except Exception:
        return f"{n:.2f}" if show_decimals else f"{int(round(n))}"



def _draw_rupee_right(c, x, y, symbol_str, amount_str, font_name, font_size):
    c.setFont(font_name, font_size)
    w_amt = c.stringWidth(amount_str, font_name, font_size)
    c.setFont("Roboto", font_size)
    w_sym = c.stringWidth(symbol_str, "Roboto", font_size)
    start_x = x - w_amt - w_sym
    c.drawString(start_x, y, symbol_str)
    c.setFont(font_name, font_size)
    c.drawString(start_x + w_sym, y, amount_str)

def _draw_pdf_header(c: canvas.Canvas, title: str, sub_id: str):
    width, height = A4
    # Top green band
    c.setFillColor(BRAND_GREEN)
    c.rect(0, height - 28 * mm, width, 28 * mm, fill=1, stroke=0)
    # Brand
    c.setFillColor(colors.white)
    c.setFont("Roboto-Bold", 18)
    c.drawString(18 * mm, height - 14 * mm, "CREATOR CONSULTANT")
    c.setFillColor(BRAND_ACCENT)
    c.setFont("Roboto", 8.5)
    c.drawString(18 * mm, height - 20 * mm, "Architecture • Engineering • Project Consultancy")
    # Title on right
    c.setFillColor(colors.white)
    c.setFont("Roboto-Bold", 22)
    c.drawRightString(width - 18 * mm, height - 14 * mm, title)
    c.setFont("Roboto", 8.5)
    c.drawRightString(width - 18 * mm, height - 20 * mm, sub_id)
    # Reset
    c.setFillColor(colors.black)


def _draw_kv(c, x, y, key, value, key_w=40 * mm, bold_value=False):
    c.setFont("Roboto", 8.5)
    c.setFillColor(BRAND_MUTED)
    c.drawString(x, y, key.upper())
    c.setFillColor(colors.black)
    c.setFont("Roboto-Bold" if bold_value else "Roboto", 11)
    c.drawString(x + key_w, y, value or "—")


def _draw_footer(c: canvas.Canvas):
    width, _ = A4
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8)
    c.drawString(18 * mm, 12 * mm, "This is a computer generated document from Creator Consultant.")
    c.drawRightString(width - 18 * mm, 12 * mm, datetime.now().strftime("Generated %d %b %Y, %H:%M"))


async def _build_receipt_pdf(payment: dict, project: dict, client_doc: Optional[dict]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    pay_date = payment.get("payment_date", "")
    try:
        pay_date_str = datetime.fromisoformat(pay_date.replace("Z", "+00:00")).strftime("%d %b %Y")
    except Exception:
        pay_date_str = pay_date[:10]

    _draw_pdf_header(c, "RECEIPT", f"Receipt ID: {payment['id'][:8].upper()}")

    y = height - 42 * mm
    # Meta
    _draw_kv(c, 18 * mm, y, "Project", f"{project.get('project_code', '')} — {project.get('name', '')}", bold_value=True)
    y -= 7 * mm
    _draw_kv(c, 18 * mm, y, "Payment Date", pay_date_str, bold_value=True)
    y -= 7 * mm
    if client_doc:
        _draw_kv(c, 18 * mm, y, "Received From", client_doc.get("name", ""), bold_value=True)
        y -= 7 * mm
        if client_doc.get("address"):
            _draw_kv(c, 18 * mm, y, "Address", client_doc.get("address", ""))
            y -= 7 * mm
        contact_bits = []
        if client_doc.get("phone"):
            contact_bits.append(client_doc["phone"])
        if client_doc.get("email"):
            contact_bits.append(client_doc["email"])
        if contact_bits:
            _draw_kv(c, 18 * mm, y, "Contact", " • ".join(contact_bits))
            y -= 7 * mm

    # Amount highlight box
    y -= 6 * mm
    box_h = 28 * mm
    c.setFillColor(BRAND_GREEN)
    c.roundRect(18 * mm, y - box_h, width - 36 * mm, box_h, 6, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Roboto", 10)
    c.drawString(24 * mm, y - 10 * mm, "AMOUNT RECEIVED")
    c.setFont("Roboto-Bold", 26)
    c.drawString(24 * mm, y - 20 * mm, f"₹ {_format_inr(payment.get('amount', 0))}")
    c.setFillColor(BRAND_ACCENT)
    c.setFont("Roboto", 8.5)
    c.drawRightString(width - 24 * mm, y - 20 * mm, "Indian Rupees")

    y = y - box_h - 10 * mm
    c.setFillColor(colors.black)

    # Summary
    _draw_kv(c, 18 * mm, y, "Project Quoted", f"₹ {_format_inr(project.get('quoted_amount', 0))}")
    y -= 6 * mm
    _draw_kv(c, 18 * mm, y, "Total Received (incl. this)", f"₹ {_format_inr(project.get('received_amount', 0))}")
    y -= 6 * mm
    _draw_kv(c, 18 * mm, y, "Outstanding Balance", f"₹ {_format_inr(project.get('outstanding_amount', 0))}", bold_value=True)
    y -= 10 * mm

    if payment.get("notes"):
        c.setFillColor(BRAND_MUTED)
        c.setFont("Roboto", 8.5)
        c.drawString(18 * mm, y, "NOTES")
        c.setFillColor(colors.black)
        c.setFont("Roboto", 10)
        c.drawString(18 * mm, y - 5 * mm, payment["notes"][:110])
        y -= 12 * mm

    # Signature
    y = max(y, 40 * mm)
    c.setStrokeColor(BRAND_MUTED)
    c.line(width - 70 * mm, 32 * mm, width - 20 * mm, 32 * mm)
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8.5)
    c.drawString(width - 70 * mm, 28 * mm, "Authorised Signatory")
    c.setFont("Roboto-Bold", 10)
    c.setFillColor(BRAND_GREEN)
    c.drawString(width - 70 * mm, 35 * mm, "For Creator Consultant")

    _draw_footer(c)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf.read()


async def _build_invoice_pdf(project: dict, client_doc: Optional[dict], architect_doc: Optional[dict]) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4

    _draw_pdf_header(c, "INVOICE", f"Project: {project.get('project_code', '')}")

    y = height - 42 * mm
    # Bill to
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8.5)
    c.drawString(18 * mm, y, "BILL TO")
    c.setFillColor(colors.black)
    c.setFont("Roboto-Bold", 13)
    y -= 6 * mm
    c.drawString(18 * mm, y, (client_doc or {}).get("name", project.get("client_name", "")) or "—")
    c.setFont("Roboto", 10)
    if client_doc:
        if client_doc.get("company"):
            y -= 5 * mm
            c.drawString(18 * mm, y, client_doc["company"])
        if client_doc.get("address"):
            y -= 5 * mm
            c.drawString(18 * mm, y, client_doc["address"][:80])
        line = " • ".join([x for x in [client_doc.get("phone"), client_doc.get("email")] if x])
        if line:
            y -= 5 * mm
            c.setFillColor(BRAND_MUTED)
            c.drawString(18 * mm, y, line)
            c.setFillColor(colors.black)

    # Meta on right
    ry = height - 42 * mm
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8.5)
    c.drawRightString(width - 18 * mm, ry, "INVOICE DATE")
    c.setFillColor(colors.black)
    c.setFont("Roboto-Bold", 12)
    c.drawRightString(width - 18 * mm, ry - 5 * mm, datetime.now().strftime("%d %b %Y"))
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8.5)
    c.drawRightString(width - 18 * mm, ry - 12 * mm, "PROJECT STATUS")
    c.setFillColor(BRAND_ACCENT if project.get("status") == "Settled" else colors.HexColor("#DC2626"))
    c.setFont("Roboto-Bold", 12)
    c.drawRightString(width - 18 * mm, ry - 17 * mm, project.get("status", "Outstanding").upper())

    # Line items table
    y -= 18 * mm
    c.setFillColor(BRAND_GREEN)
    c.rect(18 * mm, y - 8 * mm, width - 36 * mm, 8 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Roboto-Bold", 9)
    c.drawString(22 * mm, y - 5.5 * mm, "DESCRIPTION")
    c.drawRightString(width - 22 * mm, y - 5.5 * mm, "AMOUNT (INR)")

    y -= 8 * mm
    c.setFillColor(colors.black)

    # Project line
    y -= 8 * mm
    c.setFont("Roboto-Bold", 12)
    c.drawString(22 * mm, y, project.get("name", ""))
    c.setFont("Roboto", 8.5)
    c.setFillColor(BRAND_MUTED)
    y -= 5 * mm
    desc = project.get("site_location") or ""
    if desc:
        c.drawString(22 * mm, y, f"Location: {desc[:75]}")
        y -= 5 * mm
    if architect_doc and architect_doc.get("name"):
        c.drawString(22 * mm, y, f"Architect: {architect_doc['name']}")
        y -= 5 * mm

    c.setFillColor(colors.black)
    c.setFont("Roboto-Bold", 12)
    c.drawRightString(width - 22 * mm, y + 10 * mm, f"₹ {_format_inr(project.get('quoted_amount', 0))}")

    # Totals box
    y -= 8 * mm
    c.setStrokeColor(BRAND_MUTED)
    c.line(18 * mm, y, width - 18 * mm, y)

    y -= 8 * mm
    c.setFont("Roboto", 10)
    c.setFillColor(BRAND_MUTED)
    c.drawRightString(width - 60 * mm, y, "Quoted Amount")
    c.setFillColor(colors.black)
    c.setFont("Roboto", 11)
    c.drawRightString(width - 22 * mm, y, f"₹ {_format_inr(project.get('quoted_amount', 0))}")

    y -= 7 * mm
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 10)
    c.drawRightString(width - 60 * mm, y, "Received")
    c.setFillColor(BRAND_ACCENT)
    c.setFont("Roboto", 11)
    c.drawRightString(width - 22 * mm, y, f"₹ {_format_inr(project.get('received_amount', 0))}")

    y -= 10 * mm
    # Outstanding highlight
    c.setFillColor(BRAND_GREEN)
    c.roundRect(width - 90 * mm, y - 4 * mm, 72 * mm, 14 * mm, 4, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Roboto-Bold", 10)
    c.drawString(width - 86 * mm, y + 3 * mm, "AMOUNT DUE")
    c.setFont("Roboto-Bold", 14)
    c.drawRightString(width - 22 * mm, y + 3 * mm, f"₹ {_format_inr(project.get('outstanding_amount', 0))}")

    # Footer notes
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8.5)
    c.drawString(18 * mm, 40 * mm, "Payment Terms: Due on receipt. Kindly pay via bank transfer, cheque or UPI.")
    c.drawString(18 * mm, 35 * mm, "Thank you for your business.")

    _draw_footer(c)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf.read()


@api_router.get("/payments/{payment_id}/receipt")
async def payment_receipt_pdf(payment_id: str):
    _deny_engineer()
    payment = await db.payments.find_one({"id": payment_id}, {"_id": 0})
    if not payment:
        raise HTTPException(404, "Payment not found")
    project = await db.projects.find_one({"id": payment["project_id"]}, {"_id": 0})
    if not project:
        raise HTTPException(404, "Project not found")
    await _enrich_project(project)
    client_doc = None
    if project.get("client_id"):
        client_doc = await db.clients.find_one({"id": project["client_id"]}, {"_id": 0})
    pdf_bytes = await _build_receipt_pdf(payment, project, client_doc)
    filename = f"receipt_{project['project_code']}_{payment_id[:8]}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@api_router.get("/projects/{project_id}/invoice")
async def project_invoice_pdf(project_id: str):
    _deny_engineer()
    project = await db.projects.find_one({"id": project_id}, {"_id": 0})
    if not project:
        raise HTTPException(404, "Project not found")
    await _enrich_project(project)
    client_doc = None
    architect_doc = None
    if project.get("client_id"):
        client_doc = await db.clients.find_one({"id": project["client_id"]}, {"_id": 0})
    if project.get("architect_id"):
        architect_doc = await db.architects.find_one({"id": project["architect_id"]}, {"_id": 0})
    pdf_bytes = await _build_invoice_pdf(project, client_doc, architect_doc)
    filename = f"invoice_{project['project_code']}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------- AUDITS ----------------------
class AuditIn(BaseModel):
    audit_code: Optional[str] = ""      # editable; auto-filled if blank
    audit_offer: Optional[str] = ""     # e.g. "Structural Audit" (free text)
    report_id: Optional[str] = ""        # editable; auto-filled if blank
    client_id: Optional[str] = None
    # Free-text client contact fields. When set, override whatever would be
    # enriched from the linked Client record. Used for one-off audits where
    # the customer isn't a recurring client.
    client_name_override: Optional[str] = ""
    client_phone_override: Optional[str] = ""
    client_email_override: Optional[str] = ""
    total_amount: Optional[float] = 0.0
    status: Optional[str] = "Outstanding"
    address: Optional[str] = ""
    audit_offer_path: Optional[str] = ""
    report_path: Optional[str] = ""


class Audit(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    audit_code: str
    audit_offer: str = ""
    report_id: str = ""
    client_id: Optional[str] = None
    client_name: Optional[str] = ""
    client_phone: Optional[str] = ""
    client_email: Optional[str] = ""
    client_name_override: Optional[str] = ""
    client_phone_override: Optional[str] = ""
    client_email_override: Optional[str] = ""
    total_amount: float = 0.0
    received_amount: float = 0.0
    outstanding_amount: float = 0.0
    status: str = "Outstanding"
    address: str = ""
    audit_offer_path: str = ""
    report_path: str = ""
    archived: bool = False
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    created_at: str


class PaginatedAudits(BaseModel):
    data: List[Audit]
    total: int



async def _next_audit_code() -> str:
    doc = await db.counters.find_one_and_update(
        {"_id": "audit_code"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    seq = doc.get("seq", 1) if doc else 1
    return f"AUD-{seq:04d}"


async def _next_report_id() -> str:
    year = datetime.now(timezone.utc).year
    doc = await db.counters.find_one_and_update(
        {"_id": f"report_id_{year}"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    seq = doc.get("seq", 1) if doc else 1
    return f"RPT-{year}-{seq:03d}"


async def _audit_offer_config() -> dict:
    """Read the configurable Audit Offer numbering setup from the `settings`
    collection. Falls back to the original hard-coded defaults so existing
    deployments don't break before the admin opens Settings."""
    doc = await db.settings.find_one({"_id": "audit_offer_series"}) or {}
    return {
        "prefix": (doc.get("prefix") or "STR/AUD-OFR").strip().strip("/"),
        "year_reset": doc.get("year_reset", True),
        "pad": int(doc.get("pad") or 3),
    }


def _format_audit_offer(prefix: str, year: int, seq: int, pad: int = 3, year_reset: bool = True) -> str:
    body = f"{prefix}/{year}/{str(seq).zfill(pad)}" if year_reset else f"{prefix}/{str(seq).zfill(pad)}"
    return body


async def _next_audit_offer_number() -> str:
    """Auto-generate the next Audit Offer Number using the admin-configured prefix."""
    cfg = await _audit_offer_config()
    year = datetime.now(timezone.utc).year
    counter_id = f"audit_offer_{year}" if cfg["year_reset"] else "audit_offer_all"
    doc = await db.counters.find_one_and_update(
        {"_id": counter_id},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    seq = doc.get("seq", 1) if doc else 1
    return _format_audit_offer(cfg["prefix"], year, seq, cfg["pad"], cfg["year_reset"])


async def _peek_next_audit_offer_number() -> str:
    """Return what the NEXT auto-generated audit_offer would be, without
    consuming the counter. Used for the form preview hint."""
    cfg = await _audit_offer_config()
    year = datetime.now(timezone.utc).year
    counter_id = f"audit_offer_{year}" if cfg["year_reset"] else "audit_offer_all"
    doc = await db.counters.find_one({"_id": counter_id})
    seq = (doc or {}).get("seq", 0) + 1
    return _format_audit_offer(cfg["prefix"], year, seq, cfg["pad"], cfg["year_reset"])




async def _enrich_audit(a: dict) -> dict:
    if a.get("client_id"):
        c = await db.clients.find_one({"id": a["client_id"]}, {"_id": 0})
        a["client_name"] = (c.get("name") if c else "") or ""
        a["client_phone"] = (c.get("phone") if c else "") or ""
        a["client_email"] = (c.get("email") if c else "") or ""
    else:
        a["client_name"] = a.get("client_name") or ""
        a["client_phone"] = a.get("client_phone") or ""
        a["client_email"] = a.get("client_email") or ""
    # Per-audit overrides win over the enriched client fields. Useful for
    # one-off audits where the customer isn't a recurring client, or where
    # the engineer wants to record a different point-of-contact for THIS audit.
    if a.get("client_name_override"):
        a["client_name"] = a["client_name_override"]
    if a.get("client_phone_override"):
        a["client_phone"] = a["client_phone_override"]
    if a.get("client_email_override"):
        a["client_email"] = a["client_email_override"]
    total = float(a.get("total_amount", 0) or 0)
    received = float(a.get("received_amount", 0) or 0)
    outstanding = max(0.0, total - received)
    a["outstanding_amount"] = outstanding
    if outstanding <= 0.009 and total > 0:
        a["status"] = "Settled"
    else:
        a["status"] = a.get("status") or "Outstanding"
        if a["status"] == "Settled":
            a["status"] = "Outstanding"
    a["audit_offer_path"] = a.get("audit_offer_path", "") or ""
    a["report_path"] = a.get("report_path", "") or a.get("file_path", "") or ""
    return a


async def _log_audit_activity(audit_id: str, audit_code: str, action: str, detail: str = ""):
    try:
        s = _current_user_stamp()
        await db.activity_log.insert_one({
            "id": _new_id(),
            "audit_id": audit_id,
            "audit_code": audit_code,
            "project_id": None,
            "project_code": "",
            "action": action,
            "detail": detail,
            "user_id": s["user_id"],
            "username": s["username"],
            "created_at": _now(),
        })
    except Exception as e:
        logger.error(f"audit activity log error: {e}")


@api_router.get("/audits/next-offer-preview")
async def audits_next_offer_preview():
    """Returns the next Audit Offer Number that will be assigned (for form hint)."""
    _deny_engineer()
    return {"number": await _peek_next_audit_offer_number()}


@api_router.get("/audits/offer-series")
async def get_audit_offer_series():
    """Inspect the current Audit Offer numbering config for the Settings UI."""
    _deny_engineer()
    cfg = await _audit_offer_config()
    year = datetime.now(timezone.utc).year
    counter_id = f"audit_offer_{year}" if cfg["year_reset"] else "audit_offer_all"
    doc = await db.counters.find_one({"_id": counter_id})
    seq = (doc or {}).get("seq", 0)
    next_seq = seq + 1
    return {
        "year": year,
        "prefix": cfg["prefix"],
        "year_reset": cfg["year_reset"],
        "pad": cfg["pad"],
        "current_seq": seq,
        "next_seq": next_seq,
        "next_code": _format_audit_offer(cfg["prefix"], year, next_seq, cfg["pad"], cfg["year_reset"]),
    }


@api_router.put("/audits/offer-series")
async def set_audit_offer_series(payload: dict = Body(...)):
    """Update the Audit Offer numbering config (admin only).

    Body may include any of: `next_seq`, `prefix`, `year_reset`, `pad`.
    Refuses changes that would collide with an existing audit_offer."""
    _require_admin()
    cfg = await _audit_offer_config()

    # --- collect new values (fall back to current config) ---
    new_prefix = str(payload.get("prefix", cfg["prefix"])).strip().strip("/")
    if not new_prefix:
        raise HTTPException(400, "Prefix cannot be empty")
    new_year_reset = bool(payload.get("year_reset", cfg["year_reset"]))
    try:
        new_pad = int(payload.get("pad", cfg["pad"]))
    except (TypeError, ValueError):
        raise HTTPException(400, "pad must be a positive integer")
    if new_pad < 1 or new_pad > 6:
        raise HTTPException(400, "pad must be between 1 and 6")

    year = datetime.now(timezone.utc).year
    counter_id = f"audit_offer_{year}" if new_year_reset else "audit_offer_all"
    # Default next_seq = current counter + 1 (i.e. don't change it if not provided)
    current_doc = await db.counters.find_one({"_id": counter_id})
    current_seq = (current_doc or {}).get("seq", 0)
    if "next_seq" in payload:
        try:
            next_seq = int(payload["next_seq"])
        except (TypeError, ValueError):
            raise HTTPException(400, "next_seq must be a positive integer")
        if next_seq < 1:
            raise HTTPException(400, "next_seq must be at least 1")
    else:
        next_seq = current_seq + 1

    candidate = _format_audit_offer(new_prefix, year, next_seq, new_pad, new_year_reset)
    clash = await db.audits.find_one({"audit_offer": candidate}, {"_id": 0, "id": 1})
    if clash:
        raise HTTPException(400, f"An audit with offer number {candidate} already exists. Pick a different starting number.")

    # --- persist config + counter ---
    await db.settings.update_one(
        {"_id": "audit_offer_series"},
        {"$set": {"prefix": new_prefix, "year_reset": new_year_reset, "pad": new_pad}},
        upsert=True,
    )
    await db.counters.update_one(
        {"_id": counter_id},
        {"$set": {"seq": next_seq - 1}},
        upsert=True,
    )
    return {
        "ok": True,
        "year": year,
        "prefix": new_prefix,
        "year_reset": new_year_reset,
        "pad": new_pad,
        "next_seq": next_seq,
        "next_code": candidate,
    }



@api_router.get("/audits/paginated", response_model=PaginatedAudits)
async def list_audits_paginated(
    page: int = 1,
    limit: int = 25,
    search: Optional[str] = None,
    archived: bool = False,
    sort_by: Optional[str] = "created_at",
    sort_dir: Optional[str] = "desc",
):
    _deny_engineer()
    query = {"archived": bool(archived)}
    if search:
        s = search.strip()
        client_ids = [c["id"] for c in await db.clients.find({"name": {"$regex": s, "$options": "i"}}, {"id": 1}).to_list(None)]
        or_conds = [
            {"audit_code": {"$regex": s, "$options": "i"}},
            {"audit_offer": {"$regex": s, "$options": "i"}},
            {"report_id": {"$regex": s, "$options": "i"}},
            {"client_name": {"$regex": s, "$options": "i"}},
            {"client_name_override": {"$regex": s, "$options": "i"}},
            {"address": {"$regex": s, "$options": "i"}},
            {"audit_offer_path": {"$regex": s, "$options": "i"}},
            {"report_path": {"$regex": s, "$options": "i"}},
        ]
        if client_ids:
            or_conds.append({"client_id": {"$in": client_ids}})
        query["$or"] = or_conds

    allowed_sorts = {
        "audit_offer": "audit_offer",
        "report_id": "report_id",
        "client_name": "client_name",
        "total_amount": "total_amount",
        "received_amount": "received_amount",
        "outstanding_amount": "outstanding_amount",
        "status": "status",
        "created_at": "created_at",
    }
    sort_field = allowed_sorts.get(sort_by, "created_at")
    sort_direction = -1 if sort_dir == "desc" else 1

    total = await db.audits.count_documents(query)
    skip = (page - 1) * limit
    items = await db.audits.find(query, {"_id": 0}).sort(sort_field, sort_direction).skip(skip).limit(limit).to_list(limit)
    for a in items:
        await _enrich_audit(a)
    return {"data": items, "total": total}


@api_router.get("/audits", response_model=List[Audit])
async def list_audits(archived: Optional[bool] = False, search: Optional[str] = None):
    _deny_engineer()
    query = {"archived": bool(archived)}
    if search:
        s = search.strip()
        query["$or"] = [
            {"audit_code": {"$regex": s, "$options": "i"}},
            {"audit_offer": {"$regex": s, "$options": "i"}},
            {"report_id": {"$regex": s, "$options": "i"}},
            {"client_name": {"$regex": s, "$options": "i"}},
            {"address": {"$regex": s, "$options": "i"}},
            {"audit_offer_path": {"$regex": s, "$options": "i"}},
            {"report_path": {"$regex": s, "$options": "i"}},
        ]
    items = await db.audits.find(query, {"_id": 0}).sort("created_at", -1).to_list(5000)
    for a in items:
        await _enrich_audit(a)
    return items


@api_router.get("/audits/{audit_id}", response_model=Audit)
async def get_audit(audit_id: str):
    _deny_engineer()
    a = await db.audits.find_one({"id": audit_id}, {"_id": 0})
    if not a:
        raise HTTPException(404, "Audit not found")
    await _enrich_audit(a)
    return a


@api_router.post("/audits", response_model=Audit)
async def create_audit(data: AuditIn):
    doc = data.model_dump()
    doc["id"] = _new_id()
    doc["audit_code"] = (doc.get("audit_code") or "").strip() or await _next_audit_code()
    doc["report_id"] = (doc.get("report_id") or "").strip() or await _next_report_id()
    # Audit Offer Number — auto-generate STR/AUD-OFR/YYYY/NNN if the engineer
    # didn't override it on the form.
    doc["audit_offer"] = (doc.get("audit_offer") or "").strip() or await _next_audit_offer_number()
    doc["received_amount"] = 0.0
    doc["archived"] = False
    doc["created_at"] = _now()
    _stamp_edit(doc)
    await _enrich_audit(doc)
    await db.audits.insert_one(doc.copy())
    await _log_audit_activity(
        doc["id"], doc["audit_code"], "AUDIT CREATED",
        f"Offer: {doc.get('audit_offer', '-')} | Client: {doc.get('client_name', '-')} | Total: {doc.get('total_amount', 0)}",
    )
    doc.pop("_id", None)
    return doc


@api_router.put("/audits/{audit_id}", response_model=Audit)
async def update_audit(audit_id: str, data: AuditIn):
    existing = await db.audits.find_one({"id": audit_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Audit not found")
    old_total = existing.get("total_amount", 0)
    update = data.model_dump(exclude_unset=True)
    # Keep the existing code/report_id/audit_offer if new value is blank
    if "audit_code" in update and not (update["audit_code"] or "").strip():
        update.pop("audit_code")
    if "report_id" in update and not (update["report_id"] or "").strip():
        update.pop("report_id")
    if "audit_offer" in update and not (update["audit_offer"] or "").strip():
        update.pop("audit_offer")
    existing.update(update)
    _stamp_edit(existing)
    await _enrich_audit(existing)
    await db.audits.update_one({"id": audit_id}, {"$set": existing})
    await _log_audit_activity(
        audit_id, existing.get("audit_code", ""), "AUDIT UPDATED",
        f"Total: {old_total} -> {existing.get('total_amount', 0)}",
    )
    existing.pop("_id", None)
    return existing


@api_router.delete("/audits/{audit_id}")
async def delete_audit(audit_id: str):
    res = await db.audits.delete_one({"id": audit_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Audit not found")
    await db.audit_payments.delete_many({"audit_id": audit_id})
    await db.audit_quote_revisions.delete_many({"audit_id": audit_id})
    await db.activity_log.delete_many({"audit_id": audit_id})
    return {"ok": True}


@api_router.post("/audits/{audit_id}/archive")
async def archive_audit(audit_id: str):
    res = await db.audits.update_one({"id": audit_id}, {"$set": {"archived": True}})
    if res.matched_count == 0:
        raise HTTPException(404, "Audit not found")
    a = await db.audits.find_one({"id": audit_id}, {"_id": 0, "audit_code": 1})
    await _log_audit_activity(audit_id, (a or {}).get("audit_code", ""), "AUDIT ARCHIVED", "")
    return {"ok": True, "archived": True}


@api_router.post("/audits/{audit_id}/unarchive")
async def unarchive_audit(audit_id: str):
    res = await db.audits.update_one({"id": audit_id}, {"$set": {"archived": False}})
    if res.matched_count == 0:
        raise HTTPException(404, "Audit not found")
    a = await db.audits.find_one({"id": audit_id}, {"_id": 0, "audit_code": 1})
    await _log_audit_activity(audit_id, (a or {}).get("audit_code", ""), "AUDIT RESTORED", "")
    return {"ok": True, "archived": False}


# ---------- Audit Payments (separate collection from project payments) ----------
class AuditPaymentIn(BaseModel):
    audit_id: str
    amount: float
    payment_date: Optional[str] = None
    notes: Optional[str] = ""


class AuditPayment(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    audit_id: str
    audit_code: str
    amount: float
    payment_date: str
    notes: str = ""
    last_edited_by_user_id: Optional[str] = None
    last_edited_by_username: Optional[str] = ""
    last_edited_at: Optional[str] = ""
    edit_history: Optional[List[dict]] = None
    created_at: str


@api_router.get("/audit-payments", response_model=List[AuditPayment])
async def list_audit_payments(audit_id: Optional[str] = None):
    q = {"audit_id": audit_id} if audit_id else {}
    items = await db.audit_payments.find(q, {"_id": 0}).sort("payment_date", -1).to_list(5000)
    return items


@api_router.post("/audit-payments", response_model=AuditPayment)
async def create_audit_payment(data: AuditPaymentIn):
    audit = await db.audits.find_one({"id": data.audit_id}, {"_id": 0})
    if not audit:
        raise HTTPException(404, "Audit not found")
    if data.amount <= 0:
        raise HTTPException(400, "Amount must be > 0")
    doc = {
        "id": _new_id(),
        "audit_id": data.audit_id,
        "audit_code": audit.get("audit_code", ""),
        "amount": float(data.amount),
        "payment_date": data.payment_date or _now(),
        "notes": data.notes or "",
        "created_at": _now(),
    }
    _stamp_edit(doc)
    await db.audit_payments.insert_one(doc.copy())
    new_received = float(audit.get("received_amount", 0)) + float(data.amount)
    audit["received_amount"] = new_received
    await _enrich_audit(audit)
    await db.audits.update_one(
        {"id": data.audit_id},
        {"$set": {
            "received_amount": new_received,
            "outstanding_amount": audit["outstanding_amount"],
            "status": audit["status"],
        }},
    )
    await _log_audit_activity(
        data.audit_id, audit.get("audit_code", ""), "PAYMENT ADDED",
        f"Amount: ₹ {float(data.amount):,.2f} | Note: {data.notes or '-'}",
    )
    doc.pop("_id", None)
    return doc


class AuditPaymentUpdate(BaseModel):
    amount: Optional[float] = None
    payment_date: Optional[str] = None
    notes: Optional[str] = None


async def _recalculate_audit_received(audit_id: str):
    audit = await db.audits.find_one({"id": audit_id}, {"_id": 0})
    if not audit:
        return
    total = 0.0
    async for p in db.audit_payments.find({"audit_id": audit_id}, {"_id": 0, "amount": 1}):
        total += float(p.get("amount", 0) or 0)
    audit["received_amount"] = total
    await _enrich_audit(audit)
    await db.audits.update_one({"id": audit_id}, {"$set": {
        "received_amount": total, "outstanding_amount": audit["outstanding_amount"], "status": audit["status"],
    }})


@api_router.put("/audit-payments/{payment_id}", response_model=AuditPayment)
async def update_audit_payment(payment_id: str, data: AuditPaymentUpdate):
    pay = await db.audit_payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(404, "Audit payment not found")
    fields = {}
    if data.amount is not None:
        if data.amount <= 0:
            raise HTTPException(400, "Amount must be > 0")
        fields["amount"] = float(data.amount)
    if data.payment_date:
        fields["payment_date"] = data.payment_date
    if data.notes is not None:
        fields["notes"] = data.notes
    if not fields:
        return pay
    _stamp_edit(fields)
    s = _current_user_stamp()
    history_entry = {
        "at": _now(), "by_user_id": s["user_id"], "by_username": s.get("username", ""),
        "old_amount": float(pay.get("amount", 0)), "new_amount": float(fields.get("amount", pay.get("amount", 0))),
        "old_date": pay.get("payment_date"), "new_date": fields.get("payment_date", pay.get("payment_date")),
        "old_notes": pay.get("notes") or "", "new_notes": fields.get("notes", pay.get("notes") or ""),
    }
    await db.audit_payments.update_one({"id": payment_id}, {"$set": fields, "$push": {"edit_history": history_entry}})
    await _recalculate_audit_received(pay["audit_id"])
    audit = await db.audits.find_one({"id": pay["audit_id"]}, {"_id": 0, "audit_code": 1})
    await _log_audit_activity(
        pay["audit_id"], (audit or {}).get("audit_code", ""), "PAYMENT EDITED",
        f"Amount: ₹ {history_entry['old_amount']:,.2f} → ₹ {history_entry['new_amount']:,.2f} | Note: {history_entry['new_notes'] or '-'}",
    )
    return await db.audit_payments.find_one({"id": payment_id}, {"_id": 0})


@api_router.delete("/audit-payments/{payment_id}")
async def delete_audit_payment(payment_id: str):
    pay = await db.audit_payments.find_one({"id": payment_id}, {"_id": 0})
    if not pay:
        raise HTTPException(404, "Audit payment not found")
    await db.audit_payments.delete_one({"id": payment_id})
    audit = await db.audits.find_one({"id": pay["audit_id"]}, {"_id": 0})
    if audit:
        new_received = max(0.0, float(audit.get("received_amount", 0)) - float(pay["amount"]))
        audit["received_amount"] = new_received
        await _enrich_audit(audit)
        await db.audits.update_one(
            {"id": pay["audit_id"]},
            {"$set": {
                "received_amount": new_received,
                "outstanding_amount": audit["outstanding_amount"],
                "status": audit["status"],
            }},
        )
        await _log_audit_activity(
            pay["audit_id"], audit.get("audit_code", ""), "PAYMENT DELETED",
            f"Amount: ₹ {float(pay['amount']):,.2f} | Note: {pay.get('notes', '-')}",
        )
    return {"ok": True}


@api_router.get("/audits/{audit_id}/activity")
async def list_audit_activity(audit_id: str):
    items = await db.activity_log.find({"audit_id": audit_id}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items


def _audit_to_project_shape(a: dict) -> dict:
    """Adapt audit dict to the shape expected by _build_invoice_pdf / _build_receipt_pdf."""
    return {
        "id": a.get("id", ""),
        "project_code": a.get("audit_code", ""),
        "name": a.get("audit_offer", "") or "Structural Audit",
        "client_id": a.get("client_id"),
        "client_name": a.get("client_name", ""),
        "client_phone": a.get("client_phone", ""),
        "client_email": a.get("client_email", ""),
        "architect_id": None,
        "architect_name": "",
        "architect_phone": "",
        "architect_email": "",
        "site_location": a.get("address", ""),
        "quoted_amount": float(a.get("total_amount", 0) or 0),
        "received_amount": float(a.get("received_amount", 0) or 0),
        "outstanding_amount": float(a.get("outstanding_amount", 0) or 0),
        "status": a.get("status", "Outstanding"),
        "notes": f"Report ID: {a.get('report_id', '')}",
        "created_at": a.get("created_at", _now()),
    }


@api_router.get("/audits/{audit_id}/invoice")
async def audit_invoice_pdf(audit_id: str):
    audit = await db.audits.find_one({"id": audit_id}, {"_id": 0})
    if not audit:
        raise HTTPException(404, "Audit not found")
    await _enrich_audit(audit)
    client_doc = None
    if audit.get("client_id"):
        client_doc = await db.clients.find_one({"id": audit["client_id"]}, {"_id": 0})
    proj_shape = _audit_to_project_shape(audit)
    pdf_bytes = await _build_invoice_pdf(proj_shape, client_doc, None)
    filename = f"invoice_{audit['audit_code']}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@api_router.get("/audit-payments/{payment_id}/receipt")
async def audit_payment_receipt_pdf(payment_id: str):
    payment = await db.audit_payments.find_one({"id": payment_id}, {"_id": 0})
    if not payment:
        raise HTTPException(404, "Audit payment not found")
    audit = await db.audits.find_one({"id": payment["audit_id"]}, {"_id": 0})
    if not audit:
        raise HTTPException(404, "Audit not found")
    await _enrich_audit(audit)
    client_doc = None
    if audit.get("client_id"):
        client_doc = await db.clients.find_one({"id": audit["client_id"]}, {"_id": 0})
    proj_shape = _audit_to_project_shape(audit)
    # The receipt builder reads payment["project_code"]; map audit_code -> project_code
    payment_shape = {**payment, "project_id": payment["audit_id"], "project_code": payment["audit_code"]}
    pdf_bytes = await _build_receipt_pdf(payment_shape, proj_shape, client_doc)
    filename = f"receipt_{audit['audit_code']}_{payment_id[:8]}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---- Audit quote revisions ----
class AuditQuoteRevisionIn(BaseModel):
    new_amount: float
    reason: Optional[str] = ""


@api_router.get("/audits/{audit_id}/revisions")
async def list_audit_revisions(audit_id: str):
    items = await db.audit_quote_revisions.find({"audit_id": audit_id}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items


@api_router.post("/audits/{audit_id}/revise-quote")
async def revise_audit_quote(audit_id: str, data: AuditQuoteRevisionIn):
    audit = await db.audits.find_one({"id": audit_id}, {"_id": 0})
    if not audit:
        raise HTTPException(404, "Audit not found")
    old_amount = float(audit.get("total_amount", 0) or 0)
    new_amount = float(data.new_amount)
    if new_amount < 0:
        raise HTTPException(400, "Amount must be >= 0")
    rev = {
        "id": _new_id(),
        "audit_id": audit_id,
        "audit_code": audit.get("audit_code", ""),
        "old_amount": old_amount,
        "new_amount": new_amount,
        "reason": data.reason or "",
        "created_at": _now(),
    }
    await db.audit_quote_revisions.insert_one(rev.copy())
    audit["total_amount"] = new_amount
    await _enrich_audit(audit)
    await db.audits.update_one(
        {"id": audit_id},
        {"$set": {
            "total_amount": new_amount,
            "outstanding_amount": audit["outstanding_amount"],
            "status": audit["status"],
        }},
    )
    await _log_audit_activity(
        audit_id, audit.get("audit_code", ""),
        "QUOTE REVISED",
        f"Old: ₹ {old_amount:,.2f} -> New: ₹ {new_amount:,.2f} | Reason: {data.reason or '-'}",
    )
    rev.pop("_id", None)
    return rev


# ---- Per-audit Excel export ----
@api_router.get("/audits/{audit_id}/export")
async def export_audit_excel(audit_id: str):
    audit = await db.audits.find_one({"id": audit_id}, {"_id": 0})
    if not audit:
        raise HTTPException(404, "Audit not found")
    await _enrich_audit(audit)
    payments = await db.audit_payments.find({"audit_id": audit_id}, {"_id": 0}).sort("payment_date", 1).to_list(5000)
    revisions = await db.audit_quote_revisions.find({"audit_id": audit_id}, {"_id": 0}).sort("created_at", 1).to_list(5000)
    activity = await db.activity_log.find({"audit_id": audit_id}, {"_id": 0}).sort("created_at", 1).to_list(5000)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Audit Info"
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="061A11")

    info_rows = [
        ("Audit ID", audit.get("audit_code", "")),
        ("Audit Offer", audit.get("audit_offer", "")),
        ("Report ID", audit.get("report_id", "")),
        ("Client", audit.get("client_name", "")),
        ("Total Amount", audit.get("total_amount", 0)),
        ("Received (INR)", audit.get("received_amount", 0)),
        ("Outstanding (INR)", audit.get("outstanding_amount", 0)),
        ("Address", audit.get("address", "")),
        ("Audit Offer Path", audit.get("audit_offer_path", "")),
        ("Report Path", audit.get("report_path", "")),
        ("Status", audit.get("status", "")),
        ("Created", audit.get("created_at", "")),
    ]
    for label, value in info_rows:
        ws.append([label, value])
    for r in range(1, len(info_rows) + 1):
        ws.cell(row=r, column=1).font = Font(bold=True)
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 50

    ws2 = wb.create_sheet("Payments")
    ws2.append(["#", "Date", "Amount (INR)", "Notes"])
    for col in range(1, 5):
        c = ws2.cell(row=1, column=col)
        c.font = header_font
        c.fill = header_fill
    for i, p in enumerate(payments, 1):
        ws2.append([i, p.get("payment_date", ""), float(p.get("amount", 0)), p.get("notes", "")])

    ws3 = wb.create_sheet("Quote Revisions")
    ws3.append(["#", "Old Amount (INR)", "New Amount (INR)", "Reason", "Date"])
    for col in range(1, 6):
        c = ws3.cell(row=1, column=col)
        c.font = header_font
        c.fill = header_fill
    for i, r in enumerate(revisions, 1):
        ws3.append([i, float(r.get("old_amount", 0)), float(r.get("new_amount", 0)), r.get("reason", ""), r.get("created_at", "")])

    ws4 = wb.create_sheet("Activity")
    ws4.append(["#", "Action", "Detail", "Date"])
    for col in range(1, 5):
        c = ws4.cell(row=1, column=col)
        c.font = header_font
        c.fill = header_fill
    for i, a in enumerate(activity, 1):
        ws4.append([i, a.get("action", ""), a.get("detail", ""), a.get("created_at", "")])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"audit_{audit.get('audit_code', 'export')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------- OFFERS ----------------------
def _effective_offer_type(offer_type: str, custom_type: str) -> str:
    if offer_type and offer_type.lower() == "other":
        return (custom_type or "Other").strip()
    return (offer_type or "").strip()


async def _enrich_offer(o: dict) -> dict:
    if o.get("client_id"):
        c = await db.clients.find_one({"id": o["client_id"]}, {"_id": 0})
        o["client_name"] = (c.get("name") if c else "") or ""
        o["client_phone"] = (c.get("phone") if c else "") or ""
        o["client_email"] = (c.get("email") if c else "") or ""
    else:
        o["client_name"] = ""
        o["client_phone"] = ""
        o["client_email"] = ""
    o["base_amount"] = float(o.get("base_amount", 0) or 0)
    o["gst_percent"] = float(o.get("gst_percent", 18) or 0)
    o["gst_amount"] = round(o["base_amount"] * o["gst_percent"] / 100.0, 2)
    o["total_amount"] = round(o["base_amount"] + o["gst_amount"], 2)
    o["effective_type"] = _effective_offer_type(o.get("offer_type", ""), o.get("custom_type", ""))
    o["custom_type"] = o.get("custom_type", "") or ""
    o["file_path"] = o.get("file_path", "") or ""
    o["description"] = o.get("description", "") or ""
    o["site_location"] = o.get("site_location", "") or ""
    o["status"] = o.get("status") or "Pending"
    o["offer_date"] = o.get("offer_date") or ""
    o["reference_no"] = o.get("reference_no") or ""
    o["notes"] = o.get("notes") or ""
    # Editable PDF content fields — normalize types
    o["subject"] = o.get("subject", "") or ""
    o["scope_of_work"] = o.get("scope_of_work", "") or ""
    ps = o.get("payment_schedule")
    o["payment_schedule"] = ps if isinstance(ps, list) else []
    tcs = o.get("terms_conditions")
    o["terms_conditions"] = tcs if isinstance(tcs, list) else []
    o["bank_details"] = o.get("bank_details", "") or ""
    o["signature_name"] = o.get("signature_name", "") or ""
    o["company_header"] = o.get("company_header", "") or ""
    o["company_tagline"] = o.get("company_tagline", "") or ""
    o["company_address"] = o.get("company_address", "") or ""
    o["intro_paragraph"] = o.get("intro_paragraph", "") or ""
    return o


@api_router.get("/offers", response_model=List[Offer])
async def list_offers(status: Optional[str] = None, search: Optional[str] = None):
    query = {}
    if status:
        query["status"] = status
    if search:
        s = search.strip()
        query["$or"] = [
            {"offer_code": {"$regex": s, "$options": "i"}},
            {"description": {"$regex": s, "$options": "i"}},
            {"client_name": {"$regex": s, "$options": "i"}},
            {"site_location": {"$regex": s, "$options": "i"}},
            {"reference_no": {"$regex": s, "$options": "i"}},
        ]
    items = await db.offers.find(query, {"_id": 0}).sort("created_at", -1).to_list(5000)
    for o in items:
        await _enrich_offer(o)
    return items


@api_router.get("/offers/{offer_id}", response_model=Offer)
async def get_offer(offer_id: str):
    o = await db.offers.find_one({"id": offer_id}, {"_id": 0})
    if not o:
        raise HTTPException(404, "Offer not found")
    await _enrich_offer(o)
    return o


@api_router.post("/offers", response_model=Offer)
async def create_offer(data: OfferIn):
    doc = data.model_dump()
    doc["id"] = _new_id()
    doc["offer_code"] = await _next_offer_code()
    doc["created_at"] = _now()
    doc["linked_project_id"] = None
    doc["linked_project_code"] = ""
    await _enrich_offer(doc)
    await db.offers.insert_one(doc.copy())
    doc.pop("_id", None)
    return doc


@api_router.put("/offers/{offer_id}", response_model=Offer)
async def update_offer(offer_id: str, data: OfferIn):
    existing = await db.offers.find_one({"id": offer_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Offer not found")
    update = data.model_dump()
    existing.update(update)
    await _enrich_offer(existing)
    await db.offers.update_one({"id": offer_id}, {"$set": existing})
    # If this offer is already linked to a project, sync offer metadata on the project
    if existing.get("linked_project_id"):
        await db.projects.update_one(
            {"id": existing["linked_project_id"]},
            {"$set": {
                "offer_type": existing["effective_type"],
                "offer_file_path": existing.get("file_path", ""),
            }},
        )
    existing.pop("_id", None)
    return existing


@api_router.delete("/offers/{offer_id}")
async def delete_offer(offer_id: str):
    res = await db.offers.delete_one({"id": offer_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Offer not found")
    # Clear offer linkage on any project pointing to it
    await db.projects.update_many(
        {"offer_id": offer_id},
        {"$set": {"offer_id": None, "offer_code": "", "offer_type": "", "offer_file_path": ""}},
    )
    return {"ok": True}


@api_router.post("/offers/{offer_id}/convert-to-project", response_model=Project)
async def convert_offer_to_project(offer_id: str):
    offer = await db.offers.find_one({"id": offer_id}, {"_id": 0})
    if not offer:
        raise HTTPException(404, "Offer not found")
    if offer.get("linked_project_id"):
        raise HTTPException(400, f"Offer already converted to project {offer.get('linked_project_code', '')}")
    await _enrich_offer(offer)
    # Create a project from this offer
    project_doc = {
        "id": _new_id(),
        "project_code": await _next_project_code(),
        "name": offer.get("description") or f"{offer.get('effective_type', 'Project')} for {offer.get('client_name', '')}".strip(),
        "client_id": offer.get("client_id"),
        "architect_id": None,
        "site_location": offer.get("site_location", ""),
        "quoted_amount": float(offer.get("total_amount", 0) or 0),  # use GST-inclusive total
        "received_amount": 0.0,
        "status": "Outstanding",
        "notes": offer.get("notes", ""),
        "offer_id": offer["id"],
        "offer_code": offer["offer_code"],
        "offer_type": offer["effective_type"],
        "offer_file_path": offer.get("file_path", ""),
        "created_at": _now(),
    }
    await _enrich_project(project_doc)
    await db.projects.insert_one(project_doc.copy())
    # Mark offer as Accepted and linked
    await db.offers.update_one(
        {"id": offer_id},
        {"$set": {
            "status": "Accepted",
            "linked_project_id": project_doc["id"],
            "linked_project_code": project_doc["project_code"],
        }},
    )
    project_doc.pop("_id", None)
    return project_doc


# ---------------------- AUTH (single shared password) ----------------------
class PasswordVerifyIn(BaseModel):
    password: str


class PasswordSetIn(BaseModel):
    current_password: Optional[str] = None  # required if password already set
    new_password: str


def _hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


@api_router.get("/auth/status")
async def auth_status():
    doc = await db.auth_config.find_one({"_id": "auth_config"})
    return {"password_set": bool(doc and doc.get("password_hash"))}


@api_router.post("/auth/verify")
async def auth_verify(data: PasswordVerifyIn):
    doc = await db.auth_config.find_one({"_id": "auth_config"})
    if not doc or not doc.get("password_hash"):
        # No password set yet — open app
        return {"ok": True, "password_set": False}
    if not _verify_password(data.password, doc["password_hash"]):
        raise HTTPException(401, "Incorrect password")
    return {"ok": True, "password_set": True}

@api_router.get("/auth/users")
async def get_all_users():
    cursor = db.users.find({}, {"_id": 0, "password_hash": 0})
    return await cursor.to_list(length=None)


@api_router.post("/auth/set-password")
async def auth_set_password(data: PasswordSetIn):
    if not data.new_password or len(data.new_password) < 4:
        raise HTTPException(400, "New password must be at least 4 characters")
    existing = await db.auth_config.find_one({"_id": "auth_config"})
    if existing and existing.get("password_hash"):
        if not data.current_password or not _verify_password(data.current_password, existing["password_hash"]):
            raise HTTPException(401, "Current password is incorrect")
    new_hash = _hash_password(data.new_password)
    await db.auth_config.update_one(
        {"_id": "auth_config"},
        {"$set": {"password_hash": new_hash, "updated_at": _now()}},
        upsert=True,
    )
    return {"ok": True}


# ---------------------- OFFER PDF GENERATION ----------------------
async def _build_offer_pdf(offer: dict, client_doc: Optional[dict]) -> bytes:
    """Generate Creator RCC Consultant LLP branded offer PDF.
    All content is editable per-offer with sensible defaults."""
    # Defaults
    DEFAULT_HEADER = "CREATOR RCC CONSULTANT LLP"
    DEFAULT_TAGLINE = "Leading Project Management Consultant  |  Structural Engineer"
    DEFAULT_ADDRESS = "A-001, Siddhivinayak Park, Sector 8A, Plot No. 21, Airoli, Navi Mumbai - 400 708  |  Ph: 9987076241  |  project@creatorconsultant.net"
    DEFAULT_INTRO = (
        "We, Creator RCC Consultant LLP, are a leading structural engineering and project management "
        "consultancy authorized by BMC, NMMC and TMC. We thank you for the opportunity and are pleased "
        "to submit our offer for the captioned work as detailed below."
    )
    DEFAULT_BANK = "BANK DETAILS  |  Kotak Bank  |  A/C: Creator RCC Consultant LLP  |  A/C No: 9987076241  |  IFSC: KKBK0001360  |  Branch: Airoli, Sector 6"
    DEFAULT_SIG = "Mr. Rutvij Patel — Consulting Structural Engineer"
    DEFAULT_TCS = [
        "Taxes (GST and any other applicable levies) to be paid by the Client.",
        "Any drill-holes / chipping and their filling during testing are the responsibility of the Owner.",
        "Scope excludes any additional tests/phases not listed above; these will be charged extra by mutual agreement.",
        "Payments to be made in favour of 'CREATOR RCC CONSULTANT LLP'.",
    ]

    company_header = offer.get("company_header") or DEFAULT_HEADER
    company_tagline = offer.get("company_tagline") or DEFAULT_TAGLINE
    company_address = offer.get("company_address") or DEFAULT_ADDRESS
    intro_paragraph = offer.get("intro_paragraph") or DEFAULT_INTRO
    bank_details = offer.get("bank_details") or DEFAULT_BANK
    signature_name = offer.get("signature_name") or DEFAULT_SIG
    tcs = offer.get("terms_conditions") or DEFAULT_TCS

    base = float(offer.get("base_amount", 0) or 0)
    gst_pct = float(offer.get("gst_percent", 18) or 0)
    gst_amt = round(base * gst_pct / 100.0, 2)
    grand = round(base + gst_amt, 2)

    # Payment schedule (fallback: 50/50)
    schedule = offer.get("payment_schedule") or []
    if not schedule:
        schedule = [
            {"label": "Advance on confirmation / appointment letter", "percent": 50.0},
            {"label": "On completion of final work / submission of report", "percent": 50.0},
        ]

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle("body", parent=styles["Normal"], fontSize=10, leading=14, fontName="Roboto")

    # Header band
    c.setFillColor(BRAND_GREEN)
    c.rect(0, height - 32 * mm, width, 32 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Roboto-Bold", 18)
    c.drawString(18 * mm, height - 15 * mm, company_header[:60])
    c.setFillColor(BRAND_ACCENT)
    c.setFont("Roboto", 8.5)
    c.drawString(18 * mm, height - 21 * mm, company_tagline[:110])
    c.setFillColor(colors.white)
    c.setFont("Roboto", 8)
    c.drawString(18 * mm, height - 27 * mm, company_address[:160])

    # Reference / date
    y = height - 40 * mm
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8.5)
    c.drawString(18 * mm, y, "REF. NO.")
    c.drawRightString(width - 18 * mm, y, "DATE")
    y -= 5 * mm
    c.setFillColor(colors.black)
    c.setFont("Roboto-Bold", 12)
    c.drawString(18 * mm, y, offer.get("reference_no") or offer.get("offer_code", ""))
    odate = offer.get("offer_date") or ""
    try:
        dfmt = datetime.fromisoformat(odate.replace("Z", "+00:00")).strftime("%d-%m-%Y") if odate else datetime.now().strftime("%d-%m-%Y")
    except Exception:
        dfmt = datetime.now().strftime("%d-%m-%Y")
    c.drawRightString(width - 18 * mm, y, dfmt)

    # To
    y -= 12 * mm
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8.5)
    c.drawString(18 * mm, y, "TO,")
    y -= 5 * mm
    c.setFillColor(colors.black)
    c.setFont("Roboto-Bold", 12)
    c.drawString(18 * mm, y, (client_doc or {}).get("name") or offer.get("client_name") or "Client Name")
    c.setFont("Roboto", 10)
    if client_doc and client_doc.get("company"):
        y -= 5 * mm
        c.drawString(18 * mm, y, client_doc["company"])
    if client_doc and client_doc.get("address"):
        y -= 5 * mm
        c.drawString(18 * mm, y, client_doc["address"][:90])
    if offer.get("site_location"):
        y -= 5 * mm
        c.setFillColor(BRAND_MUTED)
        c.drawString(18 * mm, y, f"Site: {offer['site_location'][:90]}")
        c.setFillColor(colors.black)

    # Subject
    y -= 10 * mm
    c.setFillColor(BRAND_GREEN)
    c.setFont("Roboto-Bold", 12)
    subject_override = (offer.get("subject") or "").strip()
    subject = subject_override or f"SUBJECT: Proposal for {offer.get('effective_type', '')} — {offer.get('description', '')[:80]}".strip().rstrip(" —")
    if not subject.upper().startswith("SUBJECT"):
        subject = "SUBJECT: " + subject
    c.drawString(18 * mm, y, subject[:110])
    c.setFillColor(colors.black)

    # Intro
    y -= 9 * mm
    p = Paragraph(intro_paragraph, body_style)
    w_para, h_para = p.wrap(width - 36 * mm, 40 * mm)
    p.drawOn(c, 18 * mm, y - h_para)
    y -= h_para + 6 * mm

    # Scope
    c.setFillColor(BRAND_GREEN)
    c.setFont("Roboto-Bold", 10)
    c.drawString(18 * mm, y, "SCOPE OF WORK")
    c.setStrokeColor(BRAND_GREEN)
    c.line(18 * mm, y - 1.5 * mm, width - 18 * mm, y - 1.5 * mm)
    y -= 8 * mm

    scope_text = (offer.get("scope_of_work") or "").strip()
    if not scope_text:
        scope_text = offer.get("description") or f"{offer.get('effective_type', '')} consultancy services as per industry standard practices."
        if offer.get("notes"):
            scope_text += f"\n\nInclusions / Methodology: {offer['notes']}"
    p = Paragraph(scope_text.replace("<br>", "<br/>").replace("\n", "<br/>"), body_style)
    w_para, h_para = p.wrap(width - 36 * mm, 80 * mm)
    p.drawOn(c, 18 * mm, y - h_para)
    y -= h_para + 8 * mm
    c.setFillColor(colors.black)

    # Fees
    c.setFillColor(BRAND_GREEN)
    c.setFont("Roboto-Bold", 10)
    c.drawString(18 * mm, y, "PROFESSIONAL FEES")
    c.line(18 * mm, y - 1.5 * mm, width - 18 * mm, y - 1.5 * mm)
    y -= 6 * mm

    c.setFillColor(BRAND_GREEN)
    c.rect(18 * mm, y - 7 * mm, width - 36 * mm, 7 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Roboto-Bold", 9)
    c.drawString(22 * mm, y - 5 * mm, "DESCRIPTION")
    c.drawRightString(width - 22 * mm, y - 5 * mm, "AMOUNT (INR)")
    y -= 7 * mm

    def _row(label, amount, bold=False, highlight=False):
        nonlocal y
        y -= 7 * mm
        if highlight:
            c.setFillColor(BRAND_GREEN)
            c.rect(18 * mm, y - 1 * mm, width - 36 * mm, 7 * mm, fill=1, stroke=0)
            c.setFillColor(colors.white)
        else:
            c.setFillColor(colors.black)
        c.setFont("Roboto-Bold" if bold else "Roboto", 10)
        c.drawString(22 * mm, y + 1.5 * mm, label[:75])
        c.drawRightString(width - 22 * mm, y + 1.5 * mm, f"₹ {_format_inr(amount)}")
        c.setFillColor(colors.black)

    _row(f"{offer.get('effective_type', 'Consultancy')} charges as per scope above", base)
    _row(f"GST @ {gst_pct:.0f}%", gst_amt)
    _row("GRAND TOTAL (Inclusive of GST)", grand, bold=True, highlight=True)

    y -= 12 * mm

    # Payment Terms (editable list)
    c.setFillColor(BRAND_GREEN)
    c.setFont("Roboto-Bold", 10)
    c.drawString(18 * mm, y, "PAYMENT TERMS")
    c.line(18 * mm, y - 1.5 * mm, width - 18 * mm, y - 1.5 * mm)
    y -= 6 * mm
    c.setFillColor(colors.black)
    c.setFont("Roboto", 10)
    for entry in schedule:
        label = str(entry.get("label", "")).strip() or "—"
        pct = float(entry.get("percent", 0) or 0)
        amt = round(grand * pct / 100.0, 2)
        y -= 5 * mm
        c.drawString(20 * mm, y, f"• {pct:g}% {label}:  ₹ {_format_inr(amt)}")

    # T&C
    y -= 10 * mm
    c.setFillColor(BRAND_GREEN)
    c.setFont("Roboto-Bold", 10)
    c.drawString(18 * mm, y, "TERMS & CONDITIONS")
    c.line(18 * mm, y - 1.5 * mm, width - 18 * mm, y - 1.5 * mm)
    y -= 6 * mm
    c.setFillColor(colors.black)
    c.setFont("Roboto", 8.5)
    for t in tcs:
        y -= 5 * mm
        c.drawString(20 * mm, y, f"• {str(t)[:130]}")

    # Bank details
    y -= 10 * mm
    c.setFillColor(BRAND_GREEN)
    c.setFont("Roboto-Bold", 9)
    c.drawString(18 * mm, y, bank_details[:180])
    c.setFillColor(colors.black)

    # Signature
    c.setStrokeColor(BRAND_MUTED)
    c.line(width - 70 * mm, 30 * mm, width - 20 * mm, 30 * mm)
    c.setFillColor(BRAND_GREEN)
    c.setFont("Roboto-Bold", 10)
    c.drawString(width - 70 * mm, 35 * mm, "For Creator RCC Consultant LLP")
    c.setFillColor(BRAND_MUTED)
    c.setFont("Roboto", 8.5)
    c.drawString(width - 70 * mm, 26 * mm, "Authorised Signatory")
    c.setFont("Helvetica-Oblique", 8)
    c.drawString(width - 70 * mm, 22 * mm, signature_name[:60])

    _draw_footer(c)
    c.showPage()
    c.save()
    buf.seek(0)
    return buf.read()


@api_router.get("/offers/{offer_id}/pdf")
async def offer_pdf(offer_id: str):
    offer = await db.offers.find_one({"id": offer_id}, {"_id": 0})
    if not offer:
        raise HTTPException(404, "Offer not found")
    await _enrich_offer(offer)
    client_doc = None
    if offer.get("client_id"):
        client_doc = await db.clients.find_one({"id": offer["client_id"]}, {"_id": 0})
    pdf_bytes = await _build_offer_pdf(offer, client_doc)
    filename = f"offer_{offer['offer_code']}_{(offer.get('effective_type') or 'proposal').replace(' ', '_')}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------- QUOTATION & SALES ORDER PDF GENERATION ----------------------

class _ReportLabHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.current_part = []
        self.open_tags = []  # list of (tag, open_str, close_str)
        self.list_stack = []

    def _flush_part(self):
        content = ''.join(self.current_part).strip()
        while content.startswith('<br/>'):
            content = content[5:].strip()
        while content.endswith('<br/>'):
            content = content[:-5].strip()
        if content:
            close_strs = [t[2] for t in reversed(self.open_tags) if t[0] not in ('p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'ul', 'ol')]
            full_content = content + ''.join(close_strs)
            self.parts.append(full_content)
        self.current_part = []

    def _has_text_content(self):
        return any(c.strip() for c in self.current_part)

    def handle_starttag(self, tag, attrs):
        import re
        tag_lower = tag.lower()
        attr_dict = dict(attrs)
        style = attr_dict.get('style', '')

        color = None
        rgb_match = re.search(r'color:\s*rgb\((\d+),\s*(\d+),\s*(\d+)\)', style, flags=re.IGNORECASE)
        hex_match = re.search(r'color:\s*(#[0-9a-fA-F]{3,6})', style, flags=re.IGNORECASE)
        if rgb_match:
            r, g, b = map(int, rgb_match.groups())
            color = f'#{r:02x}{g:02x}{b:02x}'
        elif hex_match:
            color = hex_match.group(1)

        is_bold = bool(re.search(r'font-weight:\s*(bold|[6-9]00)', style, flags=re.IGNORECASE))
        is_italic = bool(re.search(r'font-style:\s*italic', style, flags=re.IGNORECASE))
        is_underline = bool(re.search(r'text-decoration:\s*underline', style, flags=re.IGNORECASE))

        align_match = re.search(r'text-align:\s*(center|right|justify|left)', style, flags=re.IGNORECASE)
        align_val = align_match.group(1).lower() if align_match else None

        if tag_lower in ('p', 'div', 'blockquote'):
            if self._has_text_content() and not self.current_part[-1].endswith('<br/>'):
                self.current_part.append('<br/>')
            self.open_tags.append((tag_lower, '', ''))
        elif tag_lower == 'h1':
            self._flush_part()
            self.open_tags.append((tag_lower, '<b><font size="13">', '</font></b>'))
            self.current_part.append('<b><font size="13">')
        elif tag_lower == 'h2':
            self._flush_part()
            self.open_tags.append((tag_lower, '<b><font size="11.5">', '</font></b>'))
            self.current_part.append('<b><font size="11.5">')
        elif tag_lower == 'h3':
            self._flush_part()
            self.open_tags.append((tag_lower, '<b><font size="10.5">', '</font></b>'))
            self.current_part.append('<b><font size="10.5">')
        elif tag_lower in ('h4', 'h5', 'h6'):
            self._flush_part()
            self.open_tags.append((tag_lower, '<b><font size="9.5">', '</font></b>'))
            self.current_part.append('<b><font size="9.5">')
        elif tag_lower in ('ul', 'ol'):
            self._flush_part()
            self.list_stack.append([tag_lower, 0])
            self.open_tags.append((tag_lower, '', ''))
        elif tag_lower == 'li':
            if self._has_text_content() and not self.current_part[-1].endswith('<br/>'):
                self.current_part.append('<br/>')
            prefix = ''
            if self.list_stack:
                ltype = self.list_stack[-1][0]
                self.list_stack[-1][1] += 1
                cnt = self.list_stack[-1][1]
                prefix = f'{cnt}. ' if ltype == 'ol' else '&bull; '
            else:
                prefix = '&bull; '
            self.current_part.append(prefix)
            self.open_tags.append((tag_lower, '', ''))
        elif tag_lower in ('strong', 'b'):
            self.open_tags.append((tag_lower, '<b>', '</b>'))
            self.current_part.append('<b>')
        elif tag_lower in ('em', 'i'):
            self.open_tags.append((tag_lower, '<i>', '</i>'))
            self.current_part.append('<i>')
        elif tag_lower == 'u':
            self.open_tags.append((tag_lower, '<u>', '</u>'))
            self.current_part.append('<u>')
        elif tag_lower == 'font':
            color_attr = attr_dict.get('color', color)
            f_open = f'<font color="{color_attr}">' if color_attr else '<font>'
            self.open_tags.append((tag_lower, f_open, '</font>'))
            self.current_part.append(f_open)
        elif tag_lower == 'span':
            s_open = ''
            s_close = ''
            if color:
                s_open += f'<font color="{color}">'
                s_close = '</font>' + s_close
            if is_bold:
                s_open += '<b>'
                s_close = '</b>' + s_close
            if is_italic:
                s_open += '<i>'
                s_close = '</i>' + s_close
            if is_underline:
                s_open += '<u>'
                s_close = '</u>' + s_close
            self.open_tags.append((tag_lower, s_open, s_close))
            if s_open:
                self.current_part.append(s_open)
        elif tag_lower == 'br':
            self.current_part.append('<br/>')

    def handle_endtag(self, tag):
        tag_lower = tag.lower()
        found_idx = -1
        for i in range(len(self.open_tags) - 1, -1, -1):
            if self.open_tags[i][0] == tag_lower:
                found_idx = i
                break
        if found_idx != -1:
            to_reopen = []
            while len(self.open_tags) > found_idx:
                t, o_str, c_str = self.open_tags.pop()
                if c_str:
                    self.current_part.append(c_str)
                if len(self.open_tags) > found_idx and t not in ('p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'li', 'ul', 'ol'):
                    to_reopen.append((t, o_str, c_str))
            for t, o_str, c_str in reversed(to_reopen):
                self.open_tags.append((t, o_str, c_str))
                if o_str:
                    self.current_part.append(o_str)

        if tag_lower in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            self._flush_part()
        elif tag_lower in ('ul', 'ol'):
            self._flush_part()
            if self.list_stack:
                self.list_stack.pop()

    def handle_data(self, data):
        clean_text = data.replace('\xa0', ' ').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        self.current_part.append(clean_text)

    def handle_entityref(self, name):
        if name in ('nbsp', 'xa0'):
            self.current_part.append(' ')
        elif name in ('amp', 'lt', 'gt', 'quot', 'bull'):
            self.current_part.append(f'&{name};')
        else:
            self.current_part.append(f'&{name};')

    def handle_charref(self, name):
        if name in ('160', 'xa0'):
            self.current_part.append(' ')
        else:
            self.current_part.append(f'&#{name};')

    def get_parts(self):
        self._flush_part()
        return self.parts


def _clean_quill_html(html_str: str) -> list:
    import re
    if not html_str:
        return []
    if not re.search(r'<[a-z][\s\S]*>', html_str, flags=re.IGNORECASE):
        parts = []
        for line in str(html_str).split('\n'):
            line_s = line.strip()
            if line_s:
                parts.append(line_s.replace('\xa0', ' ').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))
            else:
                parts.append('<br/>')
        return parts

    parser = _ReportLabHTMLParser()
    try:
        parser.feed(str(html_str).replace('\xa0', ' '))
        parts = parser.get_parts()
        if parts:
            return parts
    except Exception as e:
        print(f"[pdf] _clean_quill_html parser error: {e}")

    return [str(html_str)]


def _render_dynamic_footer_letterhead(lh_doc: Optional[dict] = None) -> Optional[ImageReader]:
    """Generates a composite footer letterhead ImageReader with editable phone, email, and address lines matching LH.docx."""
    base_path = ROOT_DIR / "assets" / "footer_base.png"
    if not base_path.exists():
        orig_path = ROOT_DIR / "assets" / "footer_image_original.png"
        if orig_path.exists():
            return ImageReader(str(orig_path))
        return None
    try:
        from PIL import Image, ImageDraw, ImageFont
        base = Image.open(str(base_path)).convert("RGBA")
        draw = ImageDraw.Draw(base)

        phone = (lh_doc.get("phone") if lh_doc else None) or "9987076241"
        email = (lh_doc.get("email") if lh_doc else None) or "project@creatorconsultant.net"
        addr1 = (lh_doc.get("address_line1") if lh_doc else None) or "A-001, Siddhivinayak Park, Sector 8A,"
        addr2 = (lh_doc.get("address_line2") if lh_doc else None) or "Plot No. 21, Airoli, Navi Mumbai - 400 708."

        font_paths = [
            str(ROOT_DIR / "fonts" / "LiberationSans-Bold.ttf"),
            str(ROOT_DIR / "fonts" / "Roboto-Bold.ttf"),
            str(ROOT_DIR / "fonts" / "LiberationSans-Regular.ttf"),
            str(ROOT_DIR / "fonts" / "Roboto-Regular.ttf"),
            "/usr/share/fonts/open-sans/OpenSans-Bold.ttf",
            "/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf",
            "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"
        ]
        font_path = None
        for fp in font_paths:
            if os.path.exists(fp):
                font_path = fp
                break

        def _get_font(text_str, max_w, init_sz, min_sz=13):
            if font_path and os.path.exists(font_path):
                for sz in range(init_sz, min_sz - 1, -1):
                    f = ImageFont.truetype(font_path, sz)
                    bbox = draw.textbbox((0, 0), text_str, font=f)
                    if (bbox[2] - bbox[0]) <= max_w:
                        return f
                return ImageFont.truetype(font_path, min_sz)
            return ImageFont.load_default()

        # Lines matching exact LH.docx vertical baseline coordinates & horizontal boundary
        items = [
            (str(phone).strip(), 250, 21, 102),
            (str(email).strip(), 380, 19, 131),
            (str(addr1).strip(), 500, 18, 160),
            (str(addr2).strip(), 640, 18, 188)
        ]

        for text_str, max_w, init_sz, y_pos in items:
            if not text_str:
                continue
            font_obj = _get_font(text_str, max_w, init_sz)
            bbox = draw.textbbox((0, 0), text_str, font=font_obj)
            tw = bbox[2] - bbox[0]
            draw.text((808 - tw, y_pos), text_str, font=font_obj, fill=(255, 255, 255, 255))

        buf = io.BytesIO()
        base.save(buf, format="PNG")
        buf.seek(0)
        return ImageReader(buf)
    except Exception as e:
        print(f"[pdf] Error rendering dynamic footer letterhead: {e}")
        return None


async def _build_quotation_or_so_pdf(doc: dict, client_doc: Optional[dict], doc_type: str = "QUOTATION") -> bytes:
    """Generate Creator Consultant branded Quotation / Sales Order PDF using ReportLab.
    Stamps the new footer letterhead (with editable phone, email, and address) on every page.
    """
    lh_name = doc.get("letter_head") or ""
    lh_doc = None
    if lh_name:
        lh_doc = await db.letter_heads.find_one({"$or": [{"name": lh_name}, {"letter_head_name": lh_name}]}, {"_id": 0})
    if not lh_doc:
        lh_doc = await db.letter_heads.find_one({"is_default": True}, {"_id": 0})
    if not lh_doc:
        lh_doc = await db.letter_heads.find_one({}, {"_id": 0})

    footer_img_reader = _render_dynamic_footer_letterhead(lh_doc)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    margin = 18 * mm
    LH_TOP_RESERVE = 16 * mm
    LH_BOTTOM_RESERVE = 46 * mm
    page_bottom_limit = LH_BOTTOM_RESERVE

    styles = getSampleStyleSheet()
    body_style = ParagraphStyle("qo_body", parent=styles["Normal"], fontSize=9.5, leading=14, fontName="Roboto", spaceAfter=0, spaceBefore=0)
    bold_style = ParagraphStyle("qo_bold", parent=styles["Normal"], fontSize=9.5, leading=14, fontName="Roboto-Bold", spaceAfter=0, spaceBefore=0)
    title_style = ParagraphStyle("qo_title", parent=styles["Normal"], fontSize=11, leading=15, fontName="Roboto-Bold", textColor=BRAND_GREEN, spaceAfter=0, spaceBefore=0)
    tbl_hdr_style = ParagraphStyle("qo_th", parent=styles["Normal"], fontSize=9, leading=12, fontName="Roboto-Bold", alignment=1, spaceAfter=0, spaceBefore=0)
    tbl_cell_style = ParagraphStyle("qo_tc", parent=styles["Normal"], fontSize=9, leading=12, fontName="Roboto", spaceAfter=0, spaceBefore=0)
    tbl_num_style = ParagraphStyle("qo_tn", parent=styles["Normal"], fontSize=9, leading=12, fontName="Roboto", alignment=2, spaceAfter=0, spaceBefore=0)

    page_num = 1

    def draw_footer():
        if footer_img_reader:
            c.drawImage(footer_img_reader, 0, 0, width=width, height=41.6 * mm, preserveAspectRatio=False, mask='auto')

    def header():
        if page_num == 1:
            c.setFillColor(colors.black)
            c.setFont("Roboto-Bold", 11)
            doc_no = doc.get("quotation_no") or doc.get("sales_order_no") or doc.get("id") or "DRAFT"
            c.drawString(margin, height - LH_TOP_RESERVE, doc_no)
            
            t_date = doc.get("transaction_date") or doc.get("created_at") or ""
            try:
                d_str = datetime.fromisoformat(t_date.replace("Z", "+00:00")).strftime("%d-%m-%Y") if t_date else datetime.now().strftime("%d-%m-%Y")
            except Exception:
                d_str = t_date[:10] if t_date else datetime.now().strftime("%d-%m-%Y")
            c.drawRightString(width - margin, height - LH_TOP_RESERVE, f"Date: {d_str}")

    y = height - LH_TOP_RESERVE - 14 * mm
    header()

    def check_space(needed_h):
        nonlocal y, page_num
        if y - needed_h < page_bottom_limit:
            draw_footer()
            c.showPage()
            page_num += 1
            header()
            y = height - LH_TOP_RESERVE - 5 * mm

    # To Section
    check_space(25 * mm)
    c.setFont("Roboto-Bold", 10)
    c.drawString(margin, y, "To,")
    y -= 4.5 * mm
    client_name = (client_doc or {}).get("name") or doc.get("client_name") or "Client Name"
    c.drawString(margin, y, f"{client_name},")
    y -= 4.5 * mm
    client_addr = (client_doc or {}).get("address") or doc.get("billing_address") or doc.get("address_display") or ""
    if client_addr:
        p_addr = Paragraph(client_addr.replace("<br>", "<br/>").replace("\n", "<br/>"), body_style)
        _, p_h = p_addr.wrap(width - 2 * margin, 30 * mm)
        p_addr.drawOn(c, margin, y - p_h)
        y -= p_h + 5 * mm
    else:
        y -= 4 * mm

    # Job Sub Type (Commented out as requested)
    # job_sub_type_name = doc.get("job_sub_type")
    # if job_sub_type_name:
    #     jst_doc = await db.job_sub_types.find_one({"name": job_sub_type_name})
    #     if jst_doc:
    #         check_space(15 * mm)
    #         p_jst = Paragraph(f'<font name="Roboto-Bold">Job Sub Type:</font> {job_sub_type_name}', body_style)
    #         _, s_h = p_jst.wrap(width - 2 * margin, 30 * mm)
    #         p_jst.drawOn(c, margin, y - s_h)
    #         y -= s_h + 4 * mm
    #         img_val = jst_doc.get("image")
    #         if img_val:
    #             img_bytes = None
    #             if img_val.startswith("data:image/"):
    #                 try:
    #                     _, encoded = img_val.split(",", 1)
    #                     img_bytes = base64.b64decode(encoded)
    #                 except Exception:
    #                     pass
    #             elif img_val.startswith("/api/uploads/") or img_val.startswith("http") or img_val.startswith("uploads/"):
    #                 fname = img_val.rsplit("/", 1)[-1]
    #                 for sub in ["job-sub-types", "general", "item-images", "test-images", "auditjobs"]:
    #                     fp = ROOT_DIR / "uploads" / sub / fname
    #                     if fp.exists():
    #                         try:
    #                             img_bytes = fp.read_bytes()
    #                             if fp.suffix == '.b64':
    #                                 b64_content = img_bytes.decode('utf-8')
    #                                 if "," in b64_content and b64_content.startswith("data:"):
    #                                     _, b64_str = b64_content.split(",", 1)
    #                                 else:
    #                                     b64_str = b64_content
    #                                 img_bytes = base64.b64decode(b64_str)
    #                             break
    #                         except Exception:
    #                             pass
    #             if img_bytes:
    #                 try:
    #                     ir = ImageReader(io.BytesIO(img_bytes))
    #                     img_w, img_h = ir.getSize()
    #                     max_w = 50 * mm
    #                     max_h = 35 * mm
    #                     scale = min(max_w / float(img_w), max_h / float(img_h), 1.0)
    #                     dw = img_w * scale
    #                     dh = img_h * scale
    #                     check_space(dh + 5 * mm)
    #                     c.drawImage(ir, margin, y - dh, width=dw, height=dh, preserveAspectRatio=True)
    #                     y -= dh + 6 * mm
    #                 except Exception:
    #                     pass

    # Site Address resolution
    site_address_id = doc.get("site_address") or doc.get("site_address_text") or ""
    sa_text = ""
    if site_address_id:
        if isinstance(site_address_id, str) and site_address_id.startswith("SADDR-"):
            sa_doc = await db.site_addresses.find_one({"id": site_address_id})
        elif isinstance(site_address_id, str) and site_address_id.startswith("ADDR-"):
            sa_doc = await db.addresses.find_one({"id": site_address_id})
        else:
            sa_doc = None

        if sa_doc:
            parts_sa = [sa_doc.get("address_line1"), sa_doc.get("address_line2"), sa_doc.get("city"), sa_doc.get("state"), sa_doc.get("country"), sa_doc.get("postal_code")]
            sa_text = ", ".join([str(p).strip() for p in parts_sa if p and str(p).strip()])
        else:
            sa_raw = str(site_address_id).replace("<br>", "<br/>").replace("\n", "<br/>")
            sa_text = "" if (sa_raw.startswith("SADDR-") or sa_raw.startswith("ADDR-")) else sa_raw

    # Subject: Proposal for [Job Sub-Type] - [Customer] - [Site Address] (For Design job type: omit customer name)
    check_space(15 * mm)
    job_type_val = str(doc.get("job_type") or "").strip()
    job_sub_type_val = str(doc.get("job_sub_type") or doc.get("job_type") or "").strip()
    cust_val = (client_doc or {}).get("name") or doc.get("client_name") or ""
    
    is_design = "design" in job_type_val.lower() or "design" in job_sub_type_val.lower()
    if not is_design and doc.get("job_sub_type"):
        jst_doc = await db.job_sub_types.find_one({"name": doc.get("job_sub_type")})
        if jst_doc and "design" in str(jst_doc.get("parent_job_type_name") or "").lower():
            is_design = True
    
    if doc.get("subject") and str(doc.get("subject")).strip():
        user_subj = str(doc.get("subject")).strip()
        if user_subj.lower().startswith("proposal for"):
            subj = user_subj
        else:
            subj = f"Proposal for {user_subj}"
    else:
        if is_design:
            subj_components = [p.strip() for p in [job_sub_type_val, sa_text] if p and str(p).strip()]
            if subj_components:
                subj = "Proposal for " + " - ".join(subj_components)
            else:
                subj = "Proposal for Design"
        else:
            subj_components = [p.strip() for p in [job_sub_type_val, cust_val, sa_text] if p and str(p).strip()]
            if subj_components:
                subj = "Proposal for " + " - ".join(subj_components)
            else:
                subj = f"Proposal for {cust_val or 'Client'}"

    p_subj = Paragraph(f'<font name="Roboto-Bold">Subject:</font> {subj}', body_style)
    _, s_h = p_subj.wrap(width - 2 * margin, 30 * mm)
    p_subj.drawOn(c, margin, y - s_h)
    y -= s_h + 6 * mm

    # Greetings
    greetings = doc.get("greetings")
    if (not greetings or not str(greetings).strip() or str(greetings).strip() in ["<p><br></p>", "<p></p>"]) and doc.get("job_type"):
        jt_doc = await db.job_types.find_one({"name": doc.get("job_type")})
        if jt_doc and jt_doc.get("greetings"):
            greetings = jt_doc.get("greetings")
    if not greetings or str(greetings).strip() in ["<p><br></p>", "<p></p>"]:
        greetings = ""

    check_space(25 * mm)
    
    greetings_parts = _clean_quill_html(greetings)
    if greetings_parts:
        import re
        for i, p_str in enumerate(greetings_parts):
            if p_str == '<br/>':
                y -= 3.5 * mm
                continue
            clean_s = p_str.strip()
            is_heading = False
            if re.search(r'<h[1-6][^>]*>', clean_s, re.IGNORECASE):
                is_heading = True
            else:
                text_outside_b = re.sub(r'<(b|strong)[^>]*>.*?</\1>', '', clean_s, flags=re.IGNORECASE|re.DOTALL)
                if not re.sub(r'<[^>]+>', '', text_outside_b).strip() and clean_s:
                    is_heading = True

            is_bullet = clean_s.startswith('•')
            gap = 3.5 * mm if is_heading else (1.5 * mm if is_bullet else 2.0 * mm)
            
            if is_heading and i > 0:
                y -= 2.0 * mm

            p_greet = Paragraph(p_str, body_style)
            _, g_h = p_greet.wrap(width - 2 * margin, 80 * mm)
            check_space(g_h + gap)
            p_greet.drawOn(c, margin, y - g_h)
            y -= g_h + gap
        y -= 4.5 * mm
    else:
        y -= 8 * mm

    # Pricing Details Table
    check_space(20 * mm)
    c.setFont("Roboto-Bold", 10.5)
    c.drawString(margin, y, "Pricing Details-")
    y -= 6 * mm

    raw_items = doc.get("items") or []
    items = []
    for item in raw_items:
        if isinstance(item, dict):
            c_code = str(item.get("item_code") or "").strip()
            c_name = str(item.get("item_name") or "").strip()
            c_desc = str(item.get("description") or "").strip()
            if c_code or c_name or c_desc:
                items.append(item)

    is_lumpsum = _parse_bool(doc.get("is_lumpsum"))

    if is_lumpsum:
        table_data = [[
            Paragraph("<b>Sr</b>", tbl_hdr_style),
            Paragraph("<b>Description</b>", ParagraphStyle("th_desc", parent=tbl_hdr_style, alignment=0)),
            Paragraph("<b>Amount</b>", tbl_hdr_style)
        ]]
    else:
        table_data = [[
            Paragraph("<b>Sr</b>", tbl_hdr_style),
            Paragraph("<b>Description</b>", ParagraphStyle("th_desc", parent=tbl_hdr_style, alignment=0)),
            Paragraph("<b>Number</b>", tbl_hdr_style),
            Paragraph("<b>Rate</b>", tbl_hdr_style),
            Paragraph("<b>Amount</b>", tbl_hdr_style)
        ]]

    for idx, item in enumerate(items):
        desc_text = str(item.get("item_code") or item.get("item_name") or item.get("description", "") or "").replace("<br>", "<br/>").replace("\n", "<br/>")
        qty_val = float(item.get("number") or item.get("qty") or 0.0)
        rate_val = float(item.get("rate", 0) or 0)
        item_amt = float(item.get("amount") or 0)
        if item_amt == 0:
            item_amt = qty_val * rate_val
        if item_amt == 0 and is_lumpsum:
            item_amt = float(doc.get("grand_total") or doc.get("net_total") or 0)
        
        if is_lumpsum:
            table_data.append([
                Paragraph(str(idx + 1), tbl_hdr_style),
                Paragraph(desc_text, tbl_cell_style),
                Paragraph(_format_inr(item_amt), tbl_num_style)
            ])
        else:
            table_data.append([
                Paragraph(str(idx + 1), tbl_hdr_style),
                Paragraph(desc_text, tbl_cell_style),
                Paragraph(f"{int(qty_val)}" if qty_val.is_integer() else f"{qty_val:.2f}", tbl_hdr_style),
                Paragraph(_format_inr(rate_val), tbl_num_style),
                Paragraph(_format_inr(item_amt), tbl_num_style)
            ])

    if is_lumpsum:
        col_widths = [14 * mm, width - 2 * margin - 42 * mm, 28 * mm]
    else:
        col_widths = [14 * mm, width - 2 * margin - 82 * mm, 28 * mm, 26 * mm, 28 * mm]
        
    t = Table(table_data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ('GRID', (0,0), (-1,-1), 0.5, colors.black),
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#E5E7EB")),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6),
    ]))
    _, t_h = t.wrap(width - 2 * margin, height)
    check_space(t_h + 5 * mm)
    t.drawOn(c, margin, y - t_h)
    y -= t_h + 8 * mm

    # Subtotal / Taxes / Total / Amount in words
    check_space(45 * mm)
    def _item_amount(item):
        a = float(item.get("amount") or 0)
        if a == 0:
            a = float(item.get("number") or item.get("qty") or 1.0) * float(item.get("rate", 0))
        return a
    sub_tot = float(doc.get("sub_total") or doc.get("net_total") or 0)
    if sub_tot == 0:
        sub_tot = sum(_item_amount(it) for it in items)

    taxes = doc.get("tax_categories_list") or doc.get("taxes") or []
    tax_total = 0.0
    tax_lines = []
    for tax in taxes:
        t_name = tax.get("name") or tax.get("account_head") or "Tax"
        t_amt = float(tax.get("amount") or tax.get("tax_amount") or tax.get("computed_amount") or 0)
        if t_amt == 0 and tax.get("tax_rate") and tax.get("charge_type") in ("On Net Total", None, ""):
            t_amt = sub_tot * float(tax.get("tax_rate", 0) or 0) / 100
        if t_amt > 0:
            tax_total += t_amt
            if "%" not in t_name and "(" not in t_name and tax.get("tax_rate"):
                tr = float(tax.get("tax_rate"))
                tr_str = f"{int(tr)}" if tr.is_integer() else f"{tr}"
                t_name = f"{t_name} ({tr_str}%)"
            tax_lines.append(f"{t_name}: Rs {t_amt:.2f}")

    for t_line in tax_lines:
        c.setFont("Roboto-Bold", 10.5)
        c.drawString(margin, y, t_line)
        y -= 6 * mm

    tot_amt = float(doc.get("total_amount") or doc.get("grand_total") or 0)
    if tot_amt == 0:
        tot_amt = float(doc.get("rounded_total") or 0)
    if tot_amt == 0:
        tot_amt = sub_tot + tax_total

    c.setFont("Roboto-Bold", 10.5)
    if tax_total > 0 or taxes:
        c.drawString(margin, y, f"Grand Total (Inclusive of GST): Rs {tot_amt:.2f}")
    else:
        c.drawString(margin, y, f"Grand Total: Rs {tot_amt:.2f}")
    y -= 6 * mm

    def _words_inr_only(num: float) -> str:
        if num == 0 or not num:
            return "Zero"
        a = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
        b = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
        num_str = str(int(round(num)))
        if len(num_str) > 9:
            return "Overflow"
        num_str = num_str.zfill(9)
        cr = int(num_str[0:2])
        lk = int(num_str[2:4])
        th = int(num_str[4:6])
        hd = int(num_str[6:7])
        rest = int(num_str[7:9])
        
        parts = []
        if cr > 0:
            parts.append((a[cr] if cr < 20 else b[cr // 10] + (" " + a[cr % 10] if cr % 10 != 0 else "")) + " Crore")
        if lk > 0:
            parts.append((a[lk] if lk < 20 else b[lk // 10] + (" " + a[lk % 10] if lk % 10 != 0 else "")) + " Lakh")
        if th > 0:
            parts.append((a[th] if th < 20 else b[th // 10] + (" " + a[th % 10] if th % 10 != 0 else "")) + " Thousand")
        if hd > 0:
            parts.append(a[hd] + " Hundred")
        if rest > 0:
            parts.append(a[rest] if rest < 20 else b[rest // 10] + (" " + a[rest % 10] if rest % 10 != 0 else ""))
        
        words_str = ", ".join([p.strip() for p in parts[:-1]]) + (f", {parts[-1].strip()}" if len(parts) > 1 else parts[0].strip()) if parts else "Zero"
        return f"INR {words_str} only."

    words = str(doc.get("amount_in_words") or doc.get("in_words") or "").strip()
    if words.startswith("INR INR"):
        words = words[4:].strip()
    if not words or "zero" in str(words).lower() or (tot_amt > 0 and "zero" in str(words).lower()):
        words = _words_inr_only(tot_amt)

    words_para = Paragraph(f"<b>Amount in Words:</b> {words}", ParagraphStyle("qo_w", parent=styles["Normal"], fontSize=10.5, leading=14, fontName="Roboto-Bold"))
    _, w_h = words_para.wrap(width - 2 * margin, 20 * mm)
    words_para.drawOn(c, margin, y - w_h + 3 * mm)
    y -= w_h + 6 * mm

    # Scope of Work section
    sow_details = doc.get("scope_of_work_details") or ""
    if (not sow_details or not str(sow_details).strip() or str(sow_details).strip() in ["<p><br></p>", "<p></p>"]) and doc.get("job_type"):
        sow_doc = await db.scope_of_works.find_one({"job_type_name": doc.get("job_type")})
        if sow_doc and sow_doc.get("details"):
            sow_details = sow_doc.get("details")
    if not sow_details or str(sow_details).strip() in ["<p><br></p>", "<p></p>"]:
        sow_details = ""

    sow_clean_parts = _clean_quill_html(sow_details)
    
    if sow_clean_parts:
        check_space(30 * mm)

        import re
        for i, p_str in enumerate(sow_clean_parts):
            if p_str == '<br/>':
                y -= 3.5 * mm
                continue
            clean_s = p_str.strip()
            is_heading = False
            if re.search(r'<h[1-6][^>]*>', clean_s, re.IGNORECASE):
                is_heading = True
            else:
                text_outside_b = re.sub(r'<(b|strong)[^>]*>.*?</\1>', '', clean_s, flags=re.IGNORECASE|re.DOTALL)
                if not re.sub(r'<[^>]+>', '', text_outside_b).strip() and clean_s:
                    is_heading = True

            is_bullet = clean_s.startswith('•')
            gap = 3.5 * mm if is_heading else (1.5 * mm if is_bullet else 2.0 * mm)

            if is_heading and i > 0:
                y -= 2.0 * mm

            p_sow = Paragraph(p_str, body_style)
            _, ps_h = p_sow.wrap(width - 2 * margin, 40 * mm)
            check_space(ps_h + gap)
            p_sow.drawOn(c, margin, y - ps_h)
            y -= ps_h + gap
        y -= 6 * mm

    test_details = doc.get("test_details") or []
    job_type = str(doc.get("job_type") or "").strip().lower()
    if job_type != "design":
        # Test Table Intro
        check_space(20 * mm)
        p_ti1 = Paragraph("<b>We shall carry out this survey & submit the report. Our professional fees will be as follows.</b>", body_style)
        _, pti1_h = p_ti1.wrap(width - 2 * margin, 25 * mm)
        p_ti1.drawOn(c, margin, y - pti1_h)
        y -= pti1_h + 4 * mm

        p_ti2 = Paragraph("<b>The cost includes NDT (Advance Test)</b>", body_style)
        _, pti2_h = p_ti2.wrap(width - 2 * margin, 25 * mm)
        p_ti2.drawOn(c, margin, y - pti2_h)
        y -= pti2_h + 5 * mm

        p_ti3 = Paragraph("<b>Following work is included -</b>", body_style)
        _, pti3_h = p_ti3.wrap(width - 2 * margin, 25 * mm)
        p_ti3.drawOn(c, margin, y - pti3_h)
        y -= pti3_h + 5 * mm

        # Tests / Scope of work
        if test_details:
            check_space(20 * mm)

            t_data = [[
                Paragraph("<b>Sr</b>", tbl_hdr_style),
                Paragraph("<b>Test Name</b>", ParagraphStyle("th_t", parent=tbl_hdr_style, alignment=0)),
                Paragraph("<b>Points</b>", tbl_hdr_style)
            ]]
            for idx, td in enumerate(test_details):
                t_data.append([
                    Paragraph(str(idx + 1), tbl_hdr_style),
                    Paragraph(str(td.get("test_name", "")), tbl_cell_style),
                    Paragraph(str(td.get("points", 0)), tbl_hdr_style)
                ])
            t_tests = Table(t_data, colWidths=[14 * mm, width - 2 * margin - 34 * mm, 20 * mm], repeatRows=1)
            t_tests.setStyle(TableStyle([
                ('GRID', (0,0), (-1,-1), 0.5, colors.black),
                ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#F1F5F9")),
                ('VALIGN', (0,0), (-1,-1), 'TOP'),
                ('TOPPADDING', (0,0), (-1,-1), 4),
                ('BOTTOMPADDING', (0,0), (-1,-1), 4),
            ]))
            _, tt_h = t_tests.wrap(width - 2 * margin, height)
            check_space(tt_h + 6 * mm)
            t_tests.drawOn(c, margin, y - tt_h)
            y -= tt_h + 8 * mm

    # Payment Schedule Table
    sch_items = doc.get("payment_schedule") or []
    if sch_items:
        check_space(25 * mm)
        c.setFont("Roboto-Bold", 10.5)
        c.drawString(margin, y, "Payment Schedule")
        y -= 6 * mm
        sch_data = [[
            Paragraph("<b>Sr</b>", tbl_hdr_style),
            Paragraph("<b>Payment Term</b>", ParagraphStyle("th_pt", parent=tbl_hdr_style, alignment=0)),
            Paragraph("<b>Portion</b>", tbl_hdr_style),
            Paragraph("<b>Amount (₹)</b>", tbl_hdr_style)
        ]]
        tot_amt_for_sch = float(doc.get("grand_total") or doc.get("rounded_total") or doc.get("net_total") or doc.get("total_amount") or 0)
        for idx, sch in enumerate(sch_items):
            portion_val = sch.get("invoice_portion", "")
            p_float = 0.0
            try:
                p_float = float(str(portion_val).replace("%", "").strip())
                portion_str = f"{p_float:.2f}".rstrip("0").rstrip(".") + "%"
            except Exception:
                portion_str = f"{portion_val}%" if portion_val and "%" not in str(portion_val) else str(portion_val)

            sch_amt = float(sch.get("payment_amount", sch.get("amount", sch.get("value", 0))) or 0)
            if sch_amt == 0 and tot_amt_for_sch > 0 and p_float > 0:
                sch_amt = (p_float / 100.0) * tot_amt_for_sch

            sch_data.append([
                Paragraph(str(idx + 1), tbl_hdr_style),
                Paragraph(str(sch.get("payment_term", "")), tbl_cell_style),
                Paragraph(portion_str, tbl_hdr_style),
                Paragraph(_format_inr(sch_amt), tbl_num_style)
            ])
        t_sch = Table(sch_data, colWidths=[14 * mm, width - 2 * margin - 64 * mm, 25 * mm, 25 * mm], repeatRows=1)
        t_sch.setStyle(TableStyle([
            ('GRID', (0,0), (-1,-1), 0.5, colors.black),
            ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#F1F5F9")),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('TOPPADDING', (0,0), (-1,-1), 4),
            ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ]))
        _, sch_h = t_sch.wrap(width - 2 * margin, height)
        check_space(sch_h + 6 * mm)
        t_sch.drawOn(c, margin, y - sch_h)
        y -= sch_h + 8 * mm

    # Terms & Conditions
    terms = doc.get("terms_conditions") or doc.get("terms") or ""
    if (not terms or not str(terms).strip() or str(terms).strip() in ["<p><br></p>", "<p></p>"]) and doc.get("tc_name"):
        tc_doc = await db.terms_and_conditions.find_one({"title": doc.get("tc_name")})
        if tc_doc and tc_doc.get("terms"):
            terms = tc_doc.get("terms")
    if not terms or str(terms).strip() in ["<p><br></p>", "<p></p>"]:
        terms = ""
    if terms:
        check_space(35 * mm)
        c.setFont("Roboto-Bold", 10.5)
        c.drawString(margin, y, "Terms & Conditions")
        y -= 6 * mm
        
        terms_parts = _clean_quill_html(terms)
        if terms_parts:
            for p_str in terms_parts:
                if p_str == '<br/>':
                    y -= 3.5 * mm
                    continue
                p_tc = Paragraph(p_str, body_style)
                _, tc_h = p_tc.wrap(width - 2 * margin, 40 * mm)
                check_space(tc_h + 2.0 * mm)
                p_tc.drawOn(c, margin, y - tc_h)
                y -= tc_h + 2.0 * mm
        y -= 6 * mm

    # Sign off & Bank Details Box
    check_space(50 * mm)
    y -= 2 * mm
    c.setFont("Roboto", 9.5)
    c.drawString(margin, y, "Thanking You,")
    c.drawString(margin, y - 4.5 * mm, "Yours faithfully,")
    
    c.setFont("Roboto-Bold", 9.5)
    c.drawString(margin, y - 32 * mm, "M/S. CREATOR RCC CONSULTANT LLP")
    c.drawString(margin, y - 36.5 * mm, "Mr. Rutvij Patel")
    c.setFont("Roboto", 9.5)
    c.drawString(margin, y - 41 * mm, "Consulting Structural Engineer")

    # Bank Box on right
    box_w = 80 * mm
    box_h = 32 * mm
    box_x = width - margin - box_w
    box_y = y - box_h - 7 * mm
    c.setStrokeColor(colors.black)
    c.setLineWidth(0.8)
    c.rect(box_x, box_y, box_w, box_h, fill=0, stroke=1)
    c.setFont("Roboto-Bold", 9.5)
    c.drawString(box_x + 3 * mm, box_y + box_h - 6 * mm, "KOTAK BANK,")
    c.setFont("Roboto", 8.5)
    c.drawString(box_x + 3 * mm, box_y + box_h - 11 * mm, "CREATOR RCC CONSULTANT LLP")
    c.drawString(box_x + 3 * mm, box_y + box_h - 16 * mm, "A/C - 9987076241")
    c.drawString(box_x + 3 * mm, box_y + box_h - 21 * mm, "IFSC - KKBK0001360")
    c.drawString(box_x + 3 * mm, box_y + box_h - 26 * mm, "Branch - Airoli, Sector 6")
    y = box_y - 6 * mm

    # Draw any test descriptions & images right at the end on a new page
    has_test_section = any((td.get("test_description") or td.get("test_image")) for td in test_details)
    if not has_test_section and test_details and doc.get("test_template"):
        try:
            t_match = await db.test_templates.find_one({"test_name": doc["test_template"]})
            if t_match and any((td.get("test_description") or td.get("test_image")) for td in t_match.get("test_details", [])):
                has_test_section = True
        except Exception:
            pass

    if has_test_section:
        draw_footer()
        c.showPage()
        page_num += 1
        header()
        y = height - LH_TOP_RESERVE - 5 * mm
        for td in test_details:
            td_desc = td.get("test_description") or ""
            td_img = td.get("test_image") or ""
            img_bytes = None

            if td_img:
                img_bytes = await _load_photo_bytes(td_img)
            elif td.get("test_name"):
                try:
                    t_match = None
                    if doc.get("test_template"):
                        t_match = await db.test_templates.find_one({"test_name": doc["test_template"]})
                    if not t_match:
                        t_match = await db.test_templates.find_one({"test_details.test_name": td.get("test_name")})
                    if t_match and t_match.get("test_details"):
                        for t_td in t_match["test_details"]:
                            if t_td.get("test_name") == td.get("test_name"):
                                if not td_desc and t_td.get("test_description"):
                                    td_desc = t_td["test_description"]
                                if t_td.get("test_image"):
                                    img_bytes = await _load_photo_bytes(t_td["test_image"])
                                break
                except Exception as e:
                    print(f"[pdf] Test template fallback failed: {e}")

            if td_desc or img_bytes:
                t_name_str = str(td.get("test_name", "Test Detail"))
                p_title = Paragraph(f"<b><u>{t_name_str}</u></b>", ParagraphStyle("td_title", parent=bold_style, fontSize=10.5, leading=14, spaceAfter=0, spaceBefore=0))
                _, title_h = p_title.wrap(width - 2 * margin, height)
                heading_total_h = 3 * mm + title_h + 4 * mm

                desc_items = []
                desc_total_h = 0
                if td_desc:
                    td_parts = _clean_quill_html(td_desc)
                    if td_parts:
                        for p_str in td_parts:
                            if p_str == '<br/>':
                                desc_items.append(('br', None, 3.5 * mm))
                                desc_total_h += 3.5 * mm
                            else:
                                p_td = Paragraph(p_str, body_style)
                                _, pd_h = p_td.wrap(width - 2 * margin, height)
                                desc_items.append(('p', p_td, pd_h, 3 * mm))
                                desc_total_h += pd_h + 3 * mm

                img_info = None
                img_total_h = 0
                if img_bytes:
                    try:
                        from PIL import Image as PILImage
                        pil_img = PILImage.open(io.BytesIO(img_bytes))
                        if pil_img.mode in ("RGBA", "LA") or (pil_img.mode == "P" and "transparency" in pil_img.info):
                            pil_img = pil_img.convert("RGBA")
                            bg = PILImage.new("RGBA", pil_img.size, (255, 255, 255, 255))
                            composited = PILImage.alpha_composite(bg, pil_img)
                            pil_img = composited.convert("RGB")
                        elif pil_img.mode != "RGB":
                            pil_img = pil_img.convert("RGB")
                        img_buf = io.BytesIO()
                        pil_img.save(img_buf, format="JPEG", quality=95)
                        img_buf.seek(0)
                        ir = ImageReader(img_buf)
                        img_w, img_h = ir.getSize()
                        max_w = width - 2 * margin - 15 * mm
                        max_h = 65 * mm
                        scale = min(max_w / float(img_w), max_h / float(img_h), 1.0)
                        dw = img_w * scale
                        dh = img_h * scale
                        img_info = (ir, dw, dh)
                        img_total_h = dh + 8 * mm
                    except Exception as e:
                        print(f"[pdf] Test image draw failed: {e}")

                test_gap = 6 * mm
                total_test_h = heading_total_h + desc_total_h + img_total_h + test_gap
                usable_page_h = (height - LH_TOP_RESERVE - 5 * mm) - page_bottom_limit

                if total_test_h <= usable_page_h:
                    if y - total_test_h < page_bottom_limit:
                        draw_footer()
                        c.showPage()
                        page_num += 1
                        header()
                        y = height - LH_TOP_RESERVE - 5 * mm
                else:
                    if y < height - LH_TOP_RESERVE - 10 * mm:
                        draw_footer()
                        c.showPage()
                        page_num += 1
                        header()
                        y = height - LH_TOP_RESERVE - 5 * mm

                # Draw heading
                y -= 3 * mm
                p_title.drawOn(c, margin, y - title_h)
                y -= title_h + 4 * mm

                # Draw description
                for item in desc_items:
                    if item[0] == 'br':
                        y -= item[2]
                    else:
                        _, p_td, pd_h, gap = item
                        if y - pd_h < page_bottom_limit:
                            draw_footer()
                            c.showPage()
                            page_num += 1
                            header()
                            y = height - LH_TOP_RESERVE - 5 * mm
                        p_td.drawOn(c, margin, y - pd_h)
                        y -= pd_h + gap

                # Draw image
                if img_info:
                    ir, dw, dh = img_info
                    if y - dh < page_bottom_limit:
                        draw_footer()
                        c.showPage()
                        page_num += 1
                        header()
                        y = height - LH_TOP_RESERVE - 5 * mm
                    c.drawImage(ir, margin, y - dh, width=dw, height=dh, preserveAspectRatio=True)
                    y -= dh + 8 * mm

                y -= test_gap

    draw_footer()
    c.showPage()
    c.save()
    pdf_bytes = buf.getvalue()
    buf.close()
    return pdf_bytes


@api_router.get("/quotations/{quotation_id}/pdf")
async def quotation_pdf(quotation_id: str):
    doc = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Quotation not found")
    client_doc = None
    if doc.get("client_id"):
        client_doc = await db.clients.find_one({"id": doc["client_id"]}, {"_id": 0})
    pdf_bytes = await _build_quotation_or_so_pdf(doc, client_doc, doc_type="QUOTATION")
    fname = f"quotation_{doc.get('quotation_no') or doc.get('id', 'draft')}.pdf".replace(" ", "_")
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "Cache-Control": "no-cache, no-store, must-revalidate"
        }
    )


@api_router.get("/sales-orders/{so_id}/pdf")
async def sales_order_pdf(so_id: str):
    try:
        return await _sales_order_pdf_inner(so_id)
    except Exception as e:
        import traceback; traceback.print_exc(); open("err.txt", "w").write(traceback.format_exc())
        raise

async def _sales_order_pdf_inner(so_id: str):
    doc = await db.sales_orders.find_one({"id": so_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Sales Order not found")
    client_doc = None
    if doc.get("client_id"):
        client_doc = await db.clients.find_one({"id": doc["client_id"]}, {"_id": 0})
    pdf_bytes = await _build_quotation_or_so_pdf(doc, client_doc, doc_type="SALES ORDER")
    fname = f"sales_order_{doc.get('sales_order_no') or doc.get('id', 'draft')}.pdf".replace(" ", "_")
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'}
    )


# ---------------------- DASHBOARD ----------------------

@api_router.get("/dashboard/stats")
async def dashboard_stats():
    _deny_engineer()
    # Lightweight projection: we only need amounts + status for totals (no client/architect joins needed)
    projects = await db.projects.find(
        {},
        {"_id": 0, "quoted_amount": 1, "received_amount": 1, "status": 1},
    ).to_list(10000)
    total_quoted = 0.0
    total_received = 0.0
    outstanding_count = 0
    settled_count = 0
    for p in projects:
        q = float(p.get("quoted_amount", 0) or 0)
        r = float(p.get("received_amount", 0) or 0)
        total_quoted += q
        total_received += r
        # Derive effective status (same logic as _enrich_project)
        effective_status = "Settled" if (q > 0 and (q - r) <= 0) else (p.get("status") or "Outstanding")
        if effective_status == "Settled":
            settled_count += 1
        else:
            outstanding_count += 1
    return {
        "total_projects": len(projects),
        "total_clients": await db.clients.count_documents({}),
        "total_architects": await db.architects.count_documents({}),
        "total_offers": await db.offers.count_documents({}),
        "pending_offers": await db.offers.count_documents({"status": "Pending"}),
        "total_quoted": round(total_quoted, 2),
        "total_received": round(total_received, 2),
        "total_outstanding": round(total_quoted - total_received, 2),
        "outstanding_count": outstanding_count,
        "settled_count": settled_count,
    }


async def _revenue_amount_lookup():
    """Return a function payment -> revenue amount for the revenue chart and statement.

    Payments auto-recorded from a Tax Invoice hold the client payable
    (base + GST - TDS). Revenue counts the base value only: GST is excluded,
    and TDS the client deducted is still counted (it is the firm's income).
    Such payments carry taxable_amount; older ones without it are converted
    with their invoice's base/payable ratio. Manual payments are unchanged."""
    ratios: dict = {}
    for inv in await db.invoices.find({"type": "tax"}, {"_id": 0}).to_list(100000):
        no = inv.get("invoice_no")
        if not no:
            continue
        amt = _compute_invoice_amounts(inv)
        if amt["payable"] > 0:
            ratios[no] = amt["base"] / amt["payable"]

    def revenue(p: dict) -> float:
        amount = float(p.get("amount") or 0)
        if not p.get("invoice_no"):
            return amount
        if p.get("taxable_amount") is not None:
            return float(p.get("taxable_amount") or 0)
        r = ratios.get(p.get("invoice_no"))
        return round(amount * r, 2) if r else amount

    return revenue


@api_router.get("/dashboard/monthly-revenue")
async def dashboard_monthly_revenue(months: int = 12):
    _deny_engineer()
    """Aggregate received payments (projects + audits) per month for the last `months` months."""
    months = max(1, min(int(months or 12), 36))
    from collections import OrderedDict
    now = datetime.now(timezone.utc)
    # Build 'YYYY-MM' buckets in chronological order
    buckets: "OrderedDict[str, dict]" = OrderedDict()
    year, month = now.year, now.month
    keys = []
    for _ in range(months):
        keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    for k in reversed(keys):
        buckets[k] = {"month": k, "project_amount": 0.0, "audit_amount": 0.0, "other_amount": 0.0, "total": 0.0, "count": 0}

    def add(date_str: Optional[str], amount: float, kind: str):
        if not date_str:
            return
        try:
            # date_str is ISO string with tz "Z" or "+00:00"
            d = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        except Exception:
            return
        k = f"{d.year:04d}-{d.month:02d}"
        if k not in buckets:
            return
        b = buckets[k]
        b[kind] += float(amount or 0)
        b["total"] = round(b["project_amount"] + b["audit_amount"] + b["other_amount"], 2)
        b["count"] += 1

    revenue_of = await _revenue_amount_lookup()
    project_pays = await db.payments.find({}, {"_id": 0, "amount": 1, "payment_date": 1, "invoice_no": 1, "taxable_amount": 1}).to_list(100000)
    for p in project_pays:
        add(p.get("payment_date"), revenue_of(p), "project_amount")

    audit_pays = await db.audit_payments.find({}, {"_id": 0, "amount": 1, "payment_date": 1}).to_list(100000)
    for p in audit_pays:
        add(p.get("payment_date"), p.get("amount", 0), "audit_amount")

    other = await db.other_income.find({}, {"_id": 0, "amount": 1, "received_date": 1}).to_list(100000)
    for o in other:
        add(o.get("received_date"), o.get("amount", 0), "other_amount")

    rows = list(buckets.values())
    return {"months": rows, "total_received": round(sum(r["total"] for r in rows), 2)}


@api_router.get("/reports/revenue-statement/excel")
async def revenue_statement_excel(from_month: str, to_month: str):
    """Month-wise revenue statement (projects + audits + other income) as Excel. Same sources/bucketing as /dashboard/monthly-revenue."""
    _deny_engineer()
    import re as _re
    if not (_re.fullmatch(r"\d{4}-\d{2}", from_month or "") and _re.fullmatch(r"\d{4}-\d{2}", to_month or "")):
        raise HTTPException(400, "from_month and to_month must be YYYY-MM")
    fy, fm = int(from_month[:4]), int(from_month[5:])
    ty, tm = int(to_month[:4]), int(to_month[5:])
    if not (1 <= fm <= 12 and 1 <= tm <= 12):
        raise HTTPException(400, "Invalid month")
    if (fy, fm) > (ty, tm):
        raise HTTPException(400, "from_month must not be after to_month")
    span = (ty - fy) * 12 + (tm - fm) + 1
    if span > 36:
        raise HTTPException(400, "Maximum 36 months allowed")

    keys = []
    y, m = fy, fm
    for _ in range(span):
        keys.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            m, y = 1, y + 1
    months = {k: {"project": 0.0, "audit": 0.0, "other": 0.0, "count": 0, "rows": []} for k in keys}

    def bucket_of(date_str: Optional[str]):
        if not date_str:
            return None, None
        try:
            d = datetime.fromisoformat(str(date_str).replace("Z", "+00:00"))
        except Exception:
            return None, None
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return f"{d.year:04d}-{d.month:02d}", d

    def dash(v):
        v = "" if v is None else str(v).strip()
        return v if v else "-"

    projects = {p["id"]: p for p in await db.projects.find({}, {"_id": 0, "id": 1, "project_code": 1, "job_no": 1, "name": 1, "client_name": 1}).to_list(100000)}
    audits = {a["id"]: a for a in await db.audits.find({}, {"_id": 0, "id": 1, "audit_code": 1, "name": 1, "client_name": 1, "title": 1}).to_list(100000)}

    revenue_of = await _revenue_amount_lookup()
    for p in await db.payments.find({}, {"_id": 0}).to_list(100000):
        k, d = bucket_of(p.get("payment_date"))
        if k not in months:
            continue
        pr = projects.get(p.get("project_id"), {})
        rev = revenue_of(p)
        months[k]["project"] += rev
        months[k]["count"] += 1
        months[k]["rows"].append((d, "Project", dash(pr.get("job_no") or pr.get("project_code") or p.get("project_code")), dash(pr.get("name")),
                                  dash(pr.get("client_name")), dash(p.get("invoice_no")), dash(p.get("notes")), rev))
    for p in await db.audit_payments.find({}, {"_id": 0}).to_list(100000):
        k, d = bucket_of(p.get("payment_date"))
        if k not in months:
            continue
        au = audits.get(p.get("audit_id"), {})
        months[k]["audit"] += float(p.get("amount") or 0)
        months[k]["count"] += 1
        months[k]["rows"].append((d, "Audit", dash(au.get("audit_code") or p.get("audit_code")), dash(au.get("name") or au.get("title")),
                                  dash(au.get("client_name")), dash(p.get("invoice_no") or p.get("reference")), dash(p.get("notes")), float(p.get("amount") or 0)))
    for o in await db.other_income.find({}, {"_id": 0}).to_list(100000):
        k, d = bucket_of(o.get("received_date"))
        if k not in months:
            continue
        months[k]["other"] += float(o.get("amount") or 0)
        months[k]["count"] += 1
        months[k]["rows"].append((d, "Other Income", "-", OTHER_INCOME_CATEGORIES.get(o.get("category"), "Misc."),
                                  dash(o.get("received_from")), dash((o.get("mode") or "").upper()), dash(o.get("notes")), float(o.get("amount") or 0)))

    wb = openpyxl.Workbook()
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="065F46")
    total_font = Font(bold=True)
    total_fill = PatternFill("solid", fgColor="D1FAE5")
    money = '#,##0.00'

    def style_header(ws, ncols):
        for c in range(1, ncols + 1):
            cell = ws.cell(row=1, column=c)
            cell.font = head_font
            cell.fill = head_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.freeze_panes = "A2"

    def month_label(k):
        return datetime(int(k[:4]), int(k[5:]), 1).strftime("%b %Y")

    ws = wb.active
    ws.title = "Summary"
    ws.append(["Month", "Projects", "Audits", "Other Income", "Total", "No. of Receipts", "Remarks"])
    style_header(ws, 7)
    g = {"project": 0.0, "audit": 0.0, "other": 0.0, "count": 0}
    for k in keys:
        mo = months[k]
        total = mo["project"] + mo["audit"] + mo["other"]
        ws.append([month_label(k), round(mo["project"], 2), round(mo["audit"], 2), round(mo["other"], 2), round(total, 2), mo["count"], "-"])
        for key in ("project", "audit", "other", "count"):
            g[key] += mo[key]
    ws.append(["TOTAL", round(g["project"], 2), round(g["audit"], 2), round(g["other"], 2), round(g["project"] + g["audit"] + g["other"], 2), g["count"], "-"])
    for c in range(1, 8):
        ws.cell(row=ws.max_row, column=c).font = total_font
        ws.cell(row=ws.max_row, column=c).fill = total_fill
    for r in range(2, ws.max_row + 1):
        for c in range(2, 6):
            ws.cell(row=r, column=c).number_format = money
    for col, w in zip("ABCDEFG", (14, 16, 16, 16, 16, 16, 20)):
        ws.column_dimensions[col].width = w

    for k in keys:
        mo = months[k]
        sh = wb.create_sheet(title=month_label(k))
        sh.append(["Sr. No.", "Date", "Source", "Code", "Project/Category", "Client/Received From", "Invoice/Ref/Mode", "Notes", "Amount"])
        style_header(sh, 9)
        rows = sorted(mo["rows"], key=lambda r: (r[0] or datetime.min.replace(tzinfo=timezone.utc)))
        for i, r in enumerate(rows, start=1):
            sh.append([i, r[0].strftime("%d-%m-%Y") if r[0] else "-", r[1], r[2], r[3], r[4], r[5], r[6], round(r[7], 2)])
            sh.cell(row=sh.max_row, column=9).number_format = money
        sh.append(["TOTAL", "-", "-", "-", "-", "-", "-", "-", round(sum(r[7] for r in rows), 2)])
        for c in range(1, 10):
            sh.cell(row=sh.max_row, column=c).font = total_font
            sh.cell(row=sh.max_row, column=c).fill = total_fill
        sh.cell(row=sh.max_row, column=9).number_format = money
        for col, w in zip("ABCDEFGHI", (8, 12, 14, 12, 28, 28, 22, 30, 16)):
            sh.column_dimensions[col].width = w

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"Revenue_Statement_{from_month}_to_{to_month}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@api_router.get("/dashboard/site-visit-stats")
async def dashboard_site_visit_stats(days: int = 7):
    """Counts of site visits in the trailing `days` window, split by status, plus per-engineer breakdown.
    Used by the Projects dashboard 'Pending site visits this week' KPI card."""
    days = max(1, min(int(days) if days is not None else 7, 90))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    q = {"created_at": {"$gte": cutoff}}
    rows = await db.site_visits.find(q, {"_id": 0, "id": 1, "visit_code": 1, "status": 1, "created_by_user_id": 1, "created_by_username": 1, "engineer_name": 1, "inspection_title": 1, "visit_date": 1, "project_code": 1}).sort("created_at", -1).to_list(2000)

    draft = sum(1 for r in rows if (r.get("status") or "").lower() == "draft")
    submitted = sum(1 for r in rows if (r.get("status") or "").lower() == "submitted")

    by_engineer: dict = {}
    for r in rows:
        name = r.get("engineer_name") or r.get("created_by_username") or "—"
        agg = by_engineer.setdefault(name, {"name": name, "draft": 0, "submitted": 0, "total": 0})
        s = (r.get("status") or "").lower()
        if s == "draft":
            agg["draft"] += 1
        elif s == "submitted":
            agg["submitted"] += 1
        agg["total"] += 1

    return {
        "days": days,
        "total": len(rows),
        "draft": draft,
        "submitted": submitted,
        "by_engineer": sorted(by_engineer.values(), key=lambda x: -x["total"])[:10],
        "recent_drafts": [r for r in rows if (r.get("status") or "").lower() == "draft"][:5],
    }


@api_router.get("/dashboard/my-sv-weekly")
async def dashboard_my_sv_weekly(month: Optional[str] = None, engineer_id: Optional[str] = None):
    """Per-user weekly site-visit counts for the given month (YYYY-MM, defaults to current month).
    Returns 5 buckets W1..W5 with draft+submitted counts. Engineers are auto-scoped to themselves;
    admins can pass ?engineer_id= to inspect anyone (omit for 'me')."""
    user = get_current_user_safe() or {}
    if not user.get("id"):
        raise HTTPException(401, "Not authenticated")

    target_id = user["id"]
    if engineer_id and user.get("role") == "admin":
        target_id = engineer_id

    now = datetime.now(timezone.utc)
    month_str = month or f"{now.year:04d}-{now.month:02d}"
    try:
        y, m = map(int, month_str.split("-"))
    except Exception:
        raise HTTPException(400, "month must be YYYY-MM")

    # Pull all visits this user created whose visit_date starts with the requested month
    rows = await db.site_visits.find(
        {"created_by_user_id": target_id},
        {"_id": 0, "visit_date": 0 if False else 1, "status": 1, "id": 1, "project_id": 1, "project_code": 1, "created_at": 1},
    ).to_list(2000)

    # Bucket by ISO-day-of-month / 7 (W1 = days 1-7, W2 = 8-14, ...)
    buckets = [{"week": f"W{i+1}", "draft": 0, "submitted": 0, "total": 0} for i in range(5)]
    by_project: dict = {}
    for r in rows:
        d_str = (r.get("visit_date") or r.get("created_at") or "")[:10]
        if not d_str.startswith(month_str):
            continue
        try:
            day = int(d_str.split("-")[2])
        except Exception:
            continue
        idx = min(4, max(0, (day - 1) // 7))
        s = (r.get("status") or "").lower()
        if s == "draft":
            buckets[idx]["draft"] += 1
        elif s == "submitted":
            buckets[idx]["submitted"] += 1
        buckets[idx]["total"] += 1
        # Per-project tally
        pcode = r.get("project_code") or "—"
        agg = by_project.setdefault(pcode, {"project_code": pcode, "count": 0})
        agg["count"] += 1

    return {
        "month": month_str,
        "target_user_id": target_id,
        "weeks": buckets,
        "by_project": sorted(by_project.values(), key=lambda x: -x["count"])[:8],
        "total": sum(b["total"] for b in buckets),
    }


class OtherIncomeIn(BaseModel):
    amount: float
    received_date: str  # YYYY-MM-DD
    received_from: Optional[str] = ""
    mode: Optional[str] = "cash"  # cash | upi | bank | cheque | other
    category: Optional[str] = "misc"  # consultancy_fee | site_charge | misc
    notes: Optional[str] = ""


OTHER_INCOME_CATEGORIES = {"consultancy_fee": "Consultancy fee", "site_charge": "Site charge", "misc": "Misc."}


def _clean_other_income(data: OtherIncomeIn) -> dict:
    if not data.amount or data.amount <= 0:
        raise HTTPException(400, "Enter a valid amount")
    try:
        d = datetime.strptime((data.received_date or "")[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "Pick a valid received date")
    mode = (data.mode or "cash").lower()
    if mode not in ("cash", "upi", "bank", "cheque", "other"):
        mode = "other"
    cat = (data.category or "misc").lower()
    if cat not in OTHER_INCOME_CATEGORIES:
        cat = "misc"
    return {"amount": round(float(data.amount), 2), "received_date": d, "received_from": (data.received_from or "").strip()[:120],
            "mode": mode, "category": cat, "notes": (data.notes or "").strip()[:500]}


@api_router.get("/other-income")
async def list_other_income(month: Optional[str] = None, category: Optional[str] = None, limit: int = 200):
    _deny_engineer()
    q: dict = {}
    if month and len(month) == 7:
        q["received_date"] = {"$regex": f"^{month}"}
    all_rows = await db.other_income.find(q, {"_id": 0}).sort([("received_date", -1), ("created_at", -1)]).to_list(max(1, min(limit, 1000)))
    by_cat = {k: 0.0 for k in OTHER_INCOME_CATEGORIES}
    for r in all_rows:
        by_cat[r.get("category") if r.get("category") in by_cat else "misc"] += float(r.get("amount") or 0)
    rows = [r for r in all_rows if r.get("category", "misc") == category] if category in OTHER_INCOME_CATEGORIES else all_rows
    return {"items": rows, "total": round(sum(float(r.get("amount") or 0) for r in rows), 2),
            "grand_total": round(sum(by_cat.values()), 2),
            "by_category": [{"key": k, "label": v, "total": round(by_cat[k], 2)} for k, v in OTHER_INCOME_CATEGORIES.items()]}


@api_router.post("/other-income")
async def create_other_income(data: OtherIncomeIn):
    _deny_engineer()
    user = get_current_user_safe() or {}
    doc = {"id": _new_id(), **_clean_other_income(data), "created_by_user_id": user.get("id"),
           "created_by_username": user.get("username"), "created_at": _now()}
    await db.other_income.insert_one(doc)
    doc.pop("_id", None)
    return doc


@api_router.put("/other-income/{income_id}")
async def update_other_income(income_id: str, data: OtherIncomeIn):
    _deny_engineer()
    fields = {**_clean_other_income(data), "updated_at": _now()}
    r = await db.other_income.update_one({"id": income_id}, {"$set": fields})
    if r.matched_count == 0:
        raise HTTPException(404, "Entry not found")
    return await db.other_income.find_one({"id": income_id}, {"_id": 0})


@api_router.delete("/other-income/{income_id}")
async def delete_other_income(income_id: str):
    _require_admin()
    r = await db.other_income.delete_one({"id": income_id})
    if r.deleted_count == 0:
        raise HTTPException(404, "Entry not found")
    return {"ok": True}


@api_router.get("/dashboard/sv-team-monthly")
async def dashboard_sv_team_monthly(month: Optional[str] = None):
    """Admin: all site visits in a month — weekly totals, per-engineer counts and each engineer's visit list."""
    _require_admin()
    now = datetime.now(timezone.utc)
    month_str = month or f"{now.year:04d}-{now.month:02d}"
    try:
        y, m = map(int, month_str.split("-"))
    except Exception:
        raise HTTPException(400, "month must be YYYY-MM")
    rows = await db.site_visits.find(
        {"$or": [{"visit_date": {"$regex": f"^{month_str}"}}, {"visit_date": {"$in": [None, ""]}, "created_at": {"$regex": f"^{month_str}"}}]},
        {"_id": 0, "id": 1, "visit_code": 1, "project_visit_no": 1, "project_code": 1, "project_id": 1, "inspection_title": 1,
         "visit_date": 1, "created_at": 1, "status": 1, "created_by_user_id": 1, "created_by_username": 1},
    ).to_list(5000)
    users = {u["id"]: u for u in await db.users.find({}, {"_id": 0, "id": 1, "username": 1, "name": 1}).to_list(500)}
    weeks = [{"week": f"W{i+1}", "draft": 0, "submitted": 0, "total": 0} for i in range(5)]
    by_eng: dict = {}
    for r in rows:
        d_str = (r.get("visit_date") or r.get("created_at") or "")[:10]
        try:
            day = int(d_str.split("-")[2])
        except Exception:
            continue
        idx = min(4, max(0, (day - 1) // 7))
        s = (r.get("status") or "").lower()
        key = "draft" if s == "draft" else "submitted" if s == "submitted" else None
        if key:
            weeks[idx][key] += 1
        weeks[idx]["total"] += 1
        uid = r.get("created_by_user_id") or "unknown"
        u = users.get(uid, {})
        e = by_eng.setdefault(uid, {"user_id": uid, "name": u.get("name") or u.get("username") or r.get("created_by_username") or "Unknown",
                                    "draft": 0, "submitted": 0, "total": 0, "visits": []})
        if key:
            e[key] += 1
        e["total"] += 1
        e["visits"].append({"id": r["id"], "visit_code": r.get("visit_code"), "project_visit_no": r.get("project_visit_no"),
                            "project_code": r.get("project_code"), "project_id": r.get("project_id"),
                            "title": r.get("inspection_title") or "", "date": d_str, "status": s})
    for e in by_eng.values():
        e["visits"].sort(key=lambda v: v["date"], reverse=True)
    engineers = sorted(by_eng.values(), key=lambda e: -e["total"])
    return {"month": month_str, "weeks": weeks, "total": sum(w["total"] for w in weeks),
            "submitted": sum(w["submitted"] for w in weeks), "draft": sum(w["draft"] for w in weeks), "engineers": engineers}


@api_router.get("/users/{user_id}/activity")
async def user_activity_feed(user_id: str, limit: int = 100):
    """All activity_log events created by user_id, plus the user's own site visits.
    Used by the per-engineer activity feed in Settings."""
    limit = max(1, min(int(limit) if limit is not None else 100, 500))

    log_rows = await db.activity_log.find(
        {"user_id": user_id},
        {"_id": 0},
    ).sort("created_at", -1).to_list(limit)

    # Enrich with the visit_code / project_code / audit_code if missing
    for r in log_rows:
        if r.get("site_visit_id") and not r.get("site_visit_code"):
            sv = await db.site_visits.find_one({"id": r["site_visit_id"]}, {"_id": 0, "visit_code": 1})
            if sv:
                r["site_visit_code"] = sv.get("visit_code", "")
        if r.get("project_id") and not r.get("project_code"):
            p = await db.projects.find_one({"id": r["project_id"]}, {"_id": 0, "project_code": 1})
            if p:
                r["project_code"] = p.get("project_code", "")
        if r.get("audit_id") and not r.get("audit_code"):
            a = await db.audits.find_one({"id": r["audit_id"]}, {"_id": 0, "audit_code": 1})
            if a:
                r["audit_code"] = a.get("audit_code", "")

    # Also include their own site visits as a separate stream for quick scanning
    visits = await db.site_visits.find(
        {"created_by_user_id": user_id},
        {"_id": 0, "id": 1, "visit_code": 1, "inspection_title": 1, "status": 1, "visit_date": 1, "project_code": 1, "project_name": 1, "created_at": 1},
    ).sort("created_at", -1).to_list(limit)

    return {"activity": log_rows, "visits": visits}



# ---------------------- EXPORT / IMPORT ----------------------
@api_router.get("/export/excel")
async def export_excel():
    projects = await db.projects.find({}, {"_id": 0}).sort("project_code", 1).to_list(10000)
    await _enrich_projects_batch(projects)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Projects"
    headers = [
        "Project ID", "Project Name", "Client", "Architect", "Site Location",
        "Quoted (INR)", "Received (INR)", "Outstanding (INR)", "Status", "Notes",
    ]
    ws.append(headers)
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="061A11")
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    for p in projects:
        ws.append([
            p.get("project_code", ""),
            p.get("name", ""),
            p.get("client_name", ""),
            p.get("architect_name", ""),
            p.get("site_location", ""),
            p.get("quoted_amount", 0),
            p.get("received_amount", 0),
            p.get("outstanding_amount", 0),
            p.get("status", ""),
            p.get("notes", ""),
        ])

    # Auto width
    for col_idx, col in enumerate(ws.columns, 1):
        max_len = max((len(str(c.value)) for c in col if c.value is not None), default=10)
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = min(max_len + 4, 40)

    # Clients sheet
    ws2 = wb.create_sheet("Clients")
    ws2.append(["Name", "Phone", "Email", "Company", "Address"])
    for col in range(1, 6):
        c = ws2.cell(row=1, column=col)
        c.font = header_font
        c.fill = header_fill
    clients = await db.clients.find({}, {"_id": 0}).to_list(5000)
    for c in clients:
        ws2.append([c.get("name", ""), c.get("phone", ""), c.get("email", ""), c.get("company", ""), c.get("address", "")])

    # Architects sheet
    ws3 = wb.create_sheet("Architects")
    ws3.append(["Name", "Phone", "Email", "Firm"])
    for col in range(1, 5):
        c = ws3.cell(row=1, column=col)
        c.font = header_font
        c.fill = header_fill
    architects = await db.architects.find({}, {"_id": 0}).to_list(5000)
    for a in architects:
        ws3.append([a.get("name", ""), a.get("phone", ""), a.get("email", ""), a.get("firm", "")])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"creator_consultant_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@api_router.post("/import/excel")
async def import_excel(file: UploadFile = File(...)):
    content = await file.read()
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    except Exception as e:
        raise HTTPException(400, f"Invalid Excel file: {e}")

    imported = {"projects": 0, "clients": 0, "architects": 0}

    # Clients
    if "Clients" in wb.sheetnames:
        ws = wb["Clients"]
        rows = list(ws.iter_rows(values_only=True))
        for row in rows[1:]:
            if not row or not row[0]:
                continue
            name = str(row[0]).strip()
            existing = await db.clients.find_one({"name": name}, {"_id": 0})
            if existing:
                continue
            doc = {
                "id": _new_id(),
                "name": name,
                "phone": str(row[1]) if len(row) > 1 and row[1] else "",
                "email": str(row[2]) if len(row) > 2 and row[2] else "",
                "company": str(row[3]) if len(row) > 3 and row[3] else "",
                "address": str(row[4]) if len(row) > 4 and row[4] else "",
                "created_at": _now(),
            }
            await db.clients.insert_one(doc)
            imported["clients"] += 1

    # Architects
    if "Architects" in wb.sheetnames:
        ws = wb["Architects"]
        rows = list(ws.iter_rows(values_only=True))
        for row in rows[1:]:
            if not row or not row[0]:
                continue
            name = str(row[0]).strip()
            existing = await db.architects.find_one({"name": name}, {"_id": 0})
            if existing:
                continue
            doc = {
                "id": _new_id(),
                "name": name,
                "phone": str(row[1]) if len(row) > 1 and row[1] else "",
                "email": str(row[2]) if len(row) > 2 and row[2] else "",
                "firm": str(row[3]) if len(row) > 3 and row[3] else "",
                "created_at": _now(),
            }
            await db.architects.insert_one(doc)
            imported["architects"] += 1

    # Projects — from first sheet or "Projects" sheet
    proj_sheet_name = "Projects" if "Projects" in wb.sheetnames else wb.sheetnames[0]
    ws = wb[proj_sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    for row in rows[1:]:
        if not row or not row[1]:  # needs a name at least
            continue
        project_code = str(row[0]).strip() if row[0] else await _next_project_code()
        # Skip if already exists
        if await db.projects.find_one({"project_code": project_code}):
            continue

        client_name = str(row[2]).strip() if len(row) > 2 and row[2] else ""
        architect_name = str(row[3]).strip() if len(row) > 3 and row[3] else ""

        # Resolve/create client and architect
        client_id = None
        if client_name and client_name.lower() != "none":
            c = await db.clients.find_one({"name": client_name}, {"_id": 0})
            if not c:
                c = {"id": _new_id(), "name": client_name, "phone": "", "email": "", "company": "", "address": "", "created_at": _now()}
                await db.clients.insert_one(c.copy())
                imported["clients"] += 1
            client_id = c["id"]

        architect_id = None
        if architect_name and architect_name.lower() != "none":
            a = await db.architects.find_one({"name": architect_name}, {"_id": 0})
            if not a:
                a = {"id": _new_id(), "name": architect_name, "phone": "", "email": "", "firm": "", "created_at": _now()}
                await db.architects.insert_one(a.copy())
                imported["architects"] += 1
            architect_id = a["id"]

        def _num(v):
            try:
                return float(v) if v is not None and v != "" else 0.0
            except Exception:
                return 0.0

        quoted = _num(row[5] if len(row) > 5 else 0)
        received = _num(row[6] if len(row) > 6 else 0)
        status = str(row[8]).strip() if len(row) > 8 and row[8] else "Outstanding"
        notes = str(row[9]) if len(row) > 9 and row[9] else ""

        doc = {
            "id": _new_id(),
            "project_code": project_code,
            "name": str(row[1]).strip(),
            "client_id": client_id,
            "client_name": client_name,
            "architect_id": architect_id,
            "architect_name": architect_name,
            "site_location": str(row[4]) if len(row) > 4 and row[4] else "",
            "quoted_amount": quoted,
            "received_amount": received,
            "outstanding_amount": round(quoted - received, 2),
            "status": "Settled" if (quoted > 0 and received >= quoted) else (status or "Outstanding"),
            "notes": notes,
            "created_at": _now(),
        }
        await db.projects.insert_one(doc)
        imported["projects"] += 1

    return {"ok": True, "imported": imported}


@api_router.post("/import/sqlite")
async def import_sqlite(file: UploadFile = File(...), replace: bool = False):
    """Import data from an uploaded SQLite .db file (creator_consultant legacy format).
    Expects tables: clients(id, name), architects(id, name), projects(id, project_id, project_name,
    client_name, architect_name, site_location, quoted_amount, created_at), payments(id, project_id, amount, note, paid_at).
    If replace=True, clears existing data first.
    """
    import sqlite3
    import tempfile

    content = await file.read()
    if not content[:16].startswith(b"SQLite"):
        raise HTTPException(400, "Uploaded file is not a valid SQLite database")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tf.write(content)
        tmp_path = tf.name
    try:
        if replace:
            await db.projects.delete_many({})
            await db.clients.delete_many({})
            await db.architects.delete_many({})
            await db.payments.delete_many({})
            await db.counters.delete_many({})

        conn = sqlite3.connect(tmp_path)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        def _parse_dt(s):
            if not s:
                return _now()
            try:
                return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).isoformat()
            except Exception:
                return _now()

        imported = {"clients": 0, "architects": 0, "projects": 0, "payments": 0}

        # Clients (dedupe by name, keep existing)
        client_by_name = {}
        existing_clients = await db.clients.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(10000)
        for ec in existing_clients:
            client_by_name[ec["name"].strip().lower()] = ec["id"]
        try:
            cur.execute("SELECT name FROM clients")
            for r in cur.fetchall():
                nm = (r["name"] or "").strip()
                if not nm or nm.lower() == "none":
                    continue
                key = nm.lower()
                if key in client_by_name:
                    continue
                cid = _new_id()
                await db.clients.insert_one({
                    "id": cid, "name": nm, "phone": "", "email": "",
                    "company": "", "address": "", "created_at": _now(),
                })
                client_by_name[key] = cid
                imported["clients"] += 1
        except sqlite3.Error:
            pass

        # Architects
        arch_by_name = {}
        existing_arch = await db.architects.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(10000)
        for ea in existing_arch:
            arch_by_name[ea["name"].strip().lower()] = ea["id"]
        try:
            cur.execute("SELECT name FROM architects")
            for r in cur.fetchall():
                nm = (r["name"] or "").strip()
                if not nm or nm.lower() == "none":
                    continue
                key = nm.lower()
                if key in arch_by_name:
                    continue
                aid = _new_id()
                await db.architects.insert_one({
                    "id": aid, "name": nm, "phone": "", "email": "", "firm": "",
                    "created_at": _now(),
                })
                arch_by_name[key] = aid
                imported["architects"] += 1
        except sqlite3.Error:
            pass

        # Projects
        projects_by_code = {}
        existing_codes = {p["project_code"] async for p in db.projects.find({}, {"_id": 0, "project_code": 1})}
        max_seq = 0
        for code in existing_codes:
            try:
                s = int(str(code).split("-")[-1])
                if s > max_seq:
                    max_seq = s
            except Exception:
                pass
        try:
            cur.execute("SELECT * FROM projects ORDER BY id")
            for p in cur.fetchall():
                code = p["project_id"] or f"CC-{p['id']:04d}"
                if code in existing_codes:
                    projects_by_code[code] = None
                    continue
                try:
                    s = int(str(code).split("-")[-1])
                    if s > max_seq:
                        max_seq = s
                except Exception:
                    pass
                cl_name = (p["client_name"] or "").strip()
                ar_name = (p["architect_name"] or "").strip()
                pid = _new_id()
                doc = {
                    "id": pid,
                    "project_code": code,
                    "name": (p["project_name"] or "").strip() or "Untitled",
                    "client_id": client_by_name.get(cl_name.lower()),
                    "client_name": cl_name if cl_name.lower() != "none" else "",
                    "architect_id": arch_by_name.get(ar_name.lower()),
                    "architect_name": ar_name if ar_name.lower() != "none" else "",
                    "site_location": (p["site_location"] or "").strip(),
                    "quoted_amount": float(p["quoted_amount"] or 0),
                    "received_amount": 0.0,
                    "outstanding_amount": 0.0,
                    "status": "Outstanding",
                    "notes": "",
                    "archived": False,
                    "offer_id": None, "offer_code": "", "offer_type": "", "offer_file_path": "",
                    "created_at": _parse_dt(p["created_at"]),
                }
                await db.projects.insert_one(doc)
                projects_by_code[code] = pid
                imported["projects"] += 1
        except sqlite3.Error as e:
            raise HTTPException(400, f"Projects import failed: {e}")

        # Payments
        received_by_code = {}
        try:
            cur.execute("SELECT * FROM payments ORDER BY id")
            for pay in cur.fetchall():
                code = pay["project_id"]
                pid = projects_by_code.get(code)
                if not pid:
                    # project might exist from earlier — look up by code
                    existing = await db.projects.find_one({"project_code": code}, {"_id": 0, "id": 1})
                    if not existing:
                        continue
                    pid = existing["id"]
                amt = float(pay["amount"] or 0)
                if amt <= 0:
                    continue
                await db.payments.insert_one({
                    "id": _new_id(),
                    "project_id": pid,
                    "project_code": code,
                    "amount": amt,
                    "taxable_amount": amt,
                    "payment_date": _parse_dt(pay["paid_at"]),
                    "notes": (pay["note"] or "").strip(),
                    "created_at": _parse_dt(pay["paid_at"]),
                })
                received_by_code[code] = pid
                imported["payments"] += 1
        except sqlite3.Error:
            pass

        # Update totals on projects
        for code, pid in received_by_code.items():
            await _recalculate_project_received(pid)

        # Update counter
        await db.counters.update_one(
            {"_id": "project_code"}, {"$max": {"seq": max_seq}}, upsert=True
        )
        conn.close()
        return {"ok": True, "imported": imported}
    finally:
        try:
            os.unlink(tmp_path)
        except Exception:
            pass


# ---------------------- SEED ----------------------
@api_router.post("/seed")
async def seed_demo():
    """Populate demo data if DB is empty."""
    if await db.projects.count_documents({}) > 0:
        return {"ok": True, "seeded": False, "message": "Data already exists"}

    # Clients
    clients_data = [
        {"name": "M/S. Kian Dines Pvt. Ltd.", "phone": "+91 98200 11111", "email": "info@kiandines.com", "company": "Kian Dines Pvt. Ltd.", "address": "Rabale MIDC, Navi Mumbai"},
        {"name": "Mrs. Husna Ara Sayed", "phone": "+91 98765 43210", "email": "husna.sayed@example.com", "company": "", "address": "Karanja Road, Rajapal Naka"},
        {"name": "Rohan Enterprises", "phone": "+91 90000 22222", "email": "contact@rohanent.in", "company": "Rohan Enterprises", "address": "Ambernath MIDC"},
        {"name": "Sunrise Developers", "phone": "+91 91234 56789", "email": "sales@sunrisedev.in", "company": "Sunrise Developers LLP", "address": "Novo Rabale MIDC"},
    ]
    client_ids = []
    for c in clients_data:
        doc = {**c, "id": _new_id(), "created_at": _now()}
        await db.clients.insert_one(doc.copy())
        client_ids.append(doc["id"])

    # Architects
    architects_data = [
        {"name": "Tanay Mehta", "phone": "+91 99999 00001", "email": "tanay@mehtaarch.in", "firm": "Mehta & Associates"},
        {"name": "Tstg Architect", "phone": "+91 88888 00002", "email": "studio@tstg.in", "firm": "TSTG Studio"},
        {"name": "Priya Shah", "phone": "+91 77777 00003", "email": "priya@shahdesigns.in", "firm": "Shah Designs"},
    ]
    arch_ids = []
    for a in architects_data:
        doc = {**a, "id": _new_id(), "created_at": _now()}
        await db.architects.insert_one(doc.copy())
        arch_ids.append(doc["id"])

    # Projects
    projects_data = [
        {"name": "Acceptance & Supervision", "client_id": client_ids[0], "architect_id": arch_ids[1], "site_location": "Plot No - Pap R 641 Rabale Midc, Navi Mumbai", "quoted_amount": 125000, "received_amount": 50000, "status": "Outstanding", "notes": "Phase 1 supervision"},
        {"name": "Residential Plan 3269", "client_id": client_ids[2], "architect_id": arch_ids[0], "site_location": "Plot No. RTC-91, Ambernath", "quoted_amount": 85000, "received_amount": 85000, "status": "Settled", "notes": ""},
        {"name": "Industrial Shed M-85", "client_id": client_ids[2], "architect_id": arch_ids[0], "site_location": "Plot No. M-85, Ambernath MIDC", "quoted_amount": 210000, "received_amount": 210000, "status": "Settled", "notes": "Full payment received"},
        {"name": "Commercial Design 3241", "client_id": client_ids[3], "architect_id": arch_ids[0], "site_location": "Plot No - Pap - 73 Ambernath Midc", "quoted_amount": 175000, "received_amount": 75000, "status": "Outstanding", "notes": ""},
        {"name": "Acceptance & Supervision (Karanja)", "client_id": client_ids[1], "architect_id": arch_ids[1], "site_location": "Cts No - 959+959/1, House No - 92, Karanja Road, Rajapal Naka", "quoted_amount": 95000, "received_amount": 95000, "status": "Settled", "notes": ""},
        {"name": "Novo Rabale Project 3240", "client_id": client_ids[3], "architect_id": arch_ids[0], "site_location": "Plot No - 374 Novo Rabale Midc", "quoted_amount": 150000, "received_amount": 0, "status": "Outstanding", "notes": "Kickoff pending"},
        {"name": "Villa Renovation", "client_id": client_ids[1], "architect_id": arch_ids[2], "site_location": "Bandra West, Mumbai", "quoted_amount": 320000, "received_amount": 120000, "status": "Outstanding", "notes": ""},
    ]
    for p in projects_data:
        code = await _next_project_code()
        doc = {
            "id": _new_id(),
            "project_code": code,
            "name": p["name"],
            "client_id": p["client_id"],
            "architect_id": p["architect_id"],
            "site_location": p["site_location"],
            "quoted_amount": float(p["quoted_amount"]),
            "received_amount": float(p["received_amount"]),
            "status": p["status"],
            "notes": p.get("notes", ""),
            "created_at": _now(),
        }
        await _enrich_project(doc)
        await db.projects.insert_one(doc.copy())

    # Offers (sample pending + accepted)
    offers_data = [
        {
            "offer_type": "Audit", "custom_type": "",
            "client_id": client_ids[1],
            "description": "RCC-Basic-Audit of Row House",
            "site_location": "Plot 44, Sector 4, Koparkhairane, Navi Mumbai",
            "base_amount": 28000, "gst_percent": 18.0,
            "file_path": "D:\\CreatorConsultant\\Offers\\2026\\STR-AUDIT-2026-023.pdf",
            "status": "Pending",
            "reference_no": "STR/AUDIT/2026/023",
            "offer_date": _now(),
            "notes": "Half cell + Rebound Hammer + Carbonation + UPV. 50% advance.",
        },
        {
            "offer_type": "Steel", "custom_type": "",
            "client_id": client_ids[2],
            "description": "MS Structural Design & Consultancy",
            "site_location": "TTC IND. Area, Rabale MIDC, Navi Mumbai",
            "base_amount": 200000, "gst_percent": 18.0,
            "file_path": "D:\\CreatorConsultant\\Offers\\2025\\STR-QUOT-2025-160.pdf",
            "status": "Pending",
            "reference_no": "STR/QUOT/2025/160",
            "offer_date": _now(),
            "notes": "20,000 sq.ft. @ Rs 10/sq.ft.",
        },
        {
            "offer_type": "Other", "custom_type": "PMC",
            "client_id": client_ids[3],
            "description": "Project Management Consultancy",
            "site_location": "Novo Rabale MIDC",
            "base_amount": 150000, "gst_percent": 18.0,
            "file_path": "D:\\CreatorConsultant\\Offers\\2026\\PMC-offer.pdf",
            "status": "Pending",
            "reference_no": "STR/PMC/2026/005",
            "offer_date": _now(),
            "notes": "Quarterly site visits + BOQ review",
        },
    ]
    for o in offers_data:
        od = {
            "id": _new_id(),
            "offer_code": await _next_offer_code(),
            "offer_type": o["offer_type"],
            "custom_type": o["custom_type"],
            "client_id": o["client_id"],
            "description": o["description"],
            "site_location": o["site_location"],
            "base_amount": float(o["base_amount"]),
            "gst_percent": float(o["gst_percent"]),
            "file_path": o["file_path"],
            "status": o["status"],
            "offer_date": o["offer_date"],
            "reference_no": o["reference_no"],
            "notes": o["notes"],
            "linked_project_id": None,
            "linked_project_code": "",
            "created_at": _now(),
        }
        await _enrich_offer(od)
        await db.offers.insert_one(od.copy())

    return {"ok": True, "seeded": True}


# ---------------------- DOCUMENTS MODULE ----------------------

DEFAULT_DOCUMENT_TYPES = [
    ("PMC Quotation", "PMC-QT"),
    ("Inspection Report Letter", "INSP"),
    ("Acceptance Letter", "ACC"),
    ("Demolition Letter", "DEM"),
    ("Supervision Certificate", "SUP"),
    ("Stability Certificate", "STAB"),
    ("To Whomsoever It May Concern", "TWMC"),
    ("Earthquake Certificate", "EQ"),
    ("Commencement Certificate", "COM"),
    ("MCGM Certificate", "MCGM"),
    ("Plinth Completion Certificate", "PLINTH"),
    ("Column Location Certificate", "COL"),
    ("RERA Certificate", "RERA"),
    ("Lift Certificate", "LIFT"),
    ("General Certificate", "GEN"),
    ("Scaffolding Certificate", "SCAF"),
    ("Declaration Certificate", "DEC"),
]

async def _seed_tax_categories_if_missing():
    count = await db.tax_categories.count_documents({})
    if count == 0:
        logger.info("Seeding tax categories...")
        seed_data = [
            {"id": "registered-composition", "title": "Registered Composition", "source_state": "", "disabled": False, "is_inter_state": False, "is_reverse_charge": False, "created_at": _now()},
            {"id": "reverse-charge-out-state", "title": "Reverse Charge Out-State", "source_state": "", "disabled": False, "is_inter_state": True, "is_reverse_charge": True, "created_at": _now()},
            {"id": "reverse-charge-in-state", "title": "Reverse Charge In-State", "source_state": "", "disabled": False, "is_inter_state": False, "is_reverse_charge": True, "created_at": _now()},
            {"id": "out-state", "title": "Out-State", "source_state": "", "disabled": False, "is_inter_state": True, "is_reverse_charge": False, "created_at": _now()},
            {"id": "in-state", "title": "In-State", "source_state": "", "disabled": False, "is_inter_state": False, "is_reverse_charge": False, "created_at": _now()}
        ]
        await db.tax_categories.insert_many(seed_data)

async def _seed_sales_tax_templates_if_missing():
    count = await db.sales_tax_templates.count_documents({})
    if count == 0:
        logger.info("Seeding sales tax templates...")
        seed_data = [
            {
                "id": "output-gst-in-state", 
                "title": "Output GST In-state", 
                "company": "Creator Consultant", 
                "tax_category": "In-State",
                "is_default": False, 
                "disabled": False,
                "taxes": [
                    {"type": "On Net Total", "account_head": "Output CGST - CC", "tax_rate": 9.0, "amount": 0.0, "total": 0.0},
                    {"type": "On Net Total", "account_head": "Output SGST - CC", "tax_rate": 9.0, "amount": 0.0, "total": 0.0}
                ],
                "created_at": _now()
            },
            {
                "id": "output-gst-out-state", 
                "title": "Output GST Out-state", 
                "company": "Creator Consultant", 
                "tax_category": "Out-State",
                "is_default": False, 
                "disabled": False,
                "taxes": [
                    {"type": "On Net Total", "account_head": "Output IGST - CC", "tax_rate": 18.0, "amount": 0.0, "total": 0.0}
                ],
                "created_at": _now()
            }
        ]
        await db.sales_tax_templates.insert_many(seed_data)


async def _seed_document_types_if_missing():
    if await db.document_types.count_documents({}) > 0:
        # One-shot migration: drop legacy "Audit Report" doc type if it exists
        # and hasn't yet been used to issue a number (counter ≤ 0).
        await db.document_types.delete_many({
            "prefix": "AUD-RPT",
            "$or": [{"counter": {"$lte": 0}}, {"counter": {"$exists": False}}],
        })
        # One-shot migration: drop "Audit Offer" doc type entirely. Audit offer
        # numbers are now entered manually on the Audit form (no auto-numbering).
        await db.document_types.delete_many({"prefix": "AUD-OFR"})
        # One-shot migration: drop "Quotation" doc type.
        await db.document_types.delete_many({"prefix": "QT"})
        return
    now = _now()
    docs = []
    for name, prefix in DEFAULT_DOCUMENT_TYPES:
        docs.append({
            "id": _new_id(),
            "name": name,
            "prefix": prefix,
            "description": "",
            "year_reset": True,
            "counter": 0,
            "last_year": 0,
            "created_at": now,
        })
    if docs:
        await db.document_types.insert_many(docs)


async def _next_document_number(doc_type: dict) -> str:
    """Generate `STR/{prefix}/{YYYY}/{counter:03}` and atomically increment counter on the type."""
    year = datetime.now(timezone.utc).year
    if doc_type.get("year_reset", True) and (doc_type.get("last_year") or 0) != year:
        await db.document_types.update_one(
            {"id": doc_type["id"]},
            {"$set": {"counter": 1, "last_year": year}},
        )
        counter = 1
    else:
        updated = await db.document_types.find_one_and_update(
            {"id": doc_type["id"]},
            {"$inc": {"counter": 1}, "$set": {"last_year": year}},
            return_document=True,
        )
        counter = (updated or {}).get("counter", 1)
    prefix = (doc_type.get("prefix") or "DOC").strip()
    return f"STR/{prefix}/{year}/{counter:03d}"


@api_router.get("/document-types", response_model=List[DocumentType])
async def list_document_types():
    rows = await db.document_types.find({}, {"_id": 0}).sort("name", 1).to_list(1000)
    return rows


@api_router.get("/document-types/by-prefix/{prefix}/preview")
async def preview_document_number_by_prefix(prefix: str):
    """Return what the next document number WILL be for the given prefix, without
    incrementing the counter. Used to pre-fill the Audit Offer Number on the
    New Audit form so the user sees the upcoming `STR/AUD-OFR/2026/007`."""
    dt = await db.document_types.find_one({"prefix": prefix.upper()}, {"_id": 0})
    if not dt:
        raise HTTPException(404, f"No document type with prefix '{prefix}'")
    year = datetime.now(timezone.utc).year
    if dt.get("year_reset", True) and (dt.get("last_year") or 0) != year:
        next_counter = 1
    else:
        next_counter = (dt.get("counter") or 0) + 1
    number = f"STR/{dt['prefix']}/{year}/{next_counter:03d}"
    return {"number": number, "year": year, "counter": next_counter, "prefix": dt["prefix"]}


@api_router.post("/document-types", response_model=DocumentType)
async def create_document_type(data: DocumentTypeIn):
    prefix = (data.prefix or "").strip().upper().replace(" ", "-")
    if not prefix:
        raise HTTPException(400, "Prefix is required")
    if await db.document_types.find_one({"prefix": prefix}):
        raise HTTPException(400, f"A document type with prefix '{prefix}' already exists")
    doc = {
        "id": _new_id(),
        "name": data.name.strip(),
        "prefix": prefix,
        "description": data.description or "",
        "year_reset": bool(data.year_reset),
        "counter": 0,
        "last_year": 0,
        "created_at": _now(),
    }
    await db.document_types.insert_one(doc.copy())
    return doc


@api_router.put("/document-types/{type_id}", response_model=DocumentType)
async def update_document_type(type_id: str, data: DocumentTypeIn):
    existing = await db.document_types.find_one({"id": type_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Document type not found")
    prefix = (data.prefix or "").strip().upper().replace(" ", "-")
    if not prefix:
        raise HTTPException(400, "Prefix is required")
    dup = await db.document_types.find_one({"prefix": prefix, "id": {"$ne": type_id}})
    if dup:
        raise HTTPException(400, f"A document type with prefix '{prefix}' already exists")
    update = {
        "name": data.name.strip(),
        "prefix": prefix,
        "description": data.description or "",
        "year_reset": bool(data.year_reset),
    }
    await db.document_types.update_one({"id": type_id}, {"$set": update})
    merged = {**existing, **update}
    return merged


@api_router.put("/document-types/{type_id}/counter")
async def reset_document_type_counter(type_id: str, counter: int = 0, last_year: Optional[int] = None):
    existing = await db.document_types.find_one({"id": type_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Document type not found")
    new_year = last_year if last_year is not None else (existing.get("last_year") or 0)
    await db.document_types.update_one(
        {"id": type_id},
        {"$set": {"counter": max(int(counter), 0), "last_year": int(new_year)}},
    )
    return {"ok": True, "counter": int(counter), "last_year": int(new_year)}


@api_router.delete("/document-types/{type_id}")
async def delete_document_type(type_id: str):
    count = await db.documents.count_documents({"doc_type_id": type_id})
    if count > 0:
        raise HTTPException(400, f"Cannot delete — {count} document(s) exist for this type. Delete them first or rename the type.")
    res = await db.document_types.delete_one({"id": type_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Document type not found")
    return {"ok": True}


async def _enrich_document(d: dict) -> dict:
    # Backfill status field for documents created before the status feature existed
    if not d.get("status"):
        d["status"] = "confirmed" if d.get("confirmed") else "pending"
    if d.get("client_id"):
        c = await db.clients.find_one({"id": d["client_id"]}, {"_id": 0, "name": 1, "phone": 1, "email": 1, "address": 1})
        if c:
            d["client_name"] = c.get("name", "")
            d["client_phone"] = c.get("phone", "")
            d["client_email"] = c.get("email", "")
            d["client_address"] = c.get("address", "")
    if d.get("architect_id"):
        a = await db.architects.find_one({"id": d["architect_id"]}, {"_id": 0, "name": 1, "phone": 1, "email": 1, "firm": 1})
        if a:
            d["architect_name"] = a.get("name", "")
            d["architect_phone"] = a.get("phone", "")
            d["architect_email"] = a.get("email", "")
    return d


@api_router.get("/documents", response_model=List[Document])
async def list_documents(
    type_id: Optional[str] = None,
    client_id: Optional[str] = None,
    architect_id: Optional[str] = None,
    archived: Optional[bool] = False,
    search: Optional[str] = None,
):
    q: dict = {"archived": True} if archived else {"archived": {"$ne": True}}
    if type_id: q["doc_type_id"] = type_id
    if client_id: q["client_id"] = client_id
    if architect_id: q["architect_id"] = architect_id
    if search:
        rx = {"$regex": search, "$options": "i"}
        q["$or"] = [
            {"doc_number": rx}, {"doc_type_name": rx}, {"client_name": rx}, {"architect_name": rx},
            {"plot_place": rx}, {"contact_person": rx}, {"mobile": rx}, {"remark": rx},
        ]
    rows = await db.documents.find(q, {"_id": 0}).sort("created_at", -1).to_list(2000)
    for r in rows:
        await _enrich_document(r)
    return rows


@api_router.get("/documents/paginated", response_model=PaginatedDocuments)
async def list_documents_paginated(
    page: int = 1,
    limit: int = 25,
    type_id: Optional[str] = None,
    client_id: Optional[str] = None,
    architect_id: Optional[str] = None,
    archived: Optional[bool] = False,
    search: Optional[str] = None,
    sort_by: Optional[str] = "document_date",
    sort_dir: Optional[str] = "desc",
):
    q: dict = {"archived": True} if archived else {"archived": {"$ne": True}}
    if type_id: q["doc_type_id"] = type_id
    if client_id: q["client_id"] = client_id
    if architect_id: q["architect_id"] = architect_id
    if search:
        rx = {"$regex": search, "$options": "i"}
        q["$or"] = [
            {"doc_number": rx}, {"doc_type_name": rx}, {"client_name": rx}, {"architect_name": rx},
            {"plot_place": rx}, {"contact_person": rx}, {"mobile": rx}, {"remark": rx},
        ]

    total = await db.documents.count_documents(q)
    skip = (page - 1) * limit
    sort_order = -1 if sort_dir == "desc" else 1
    sort_field = sort_by if sort_by else "document_date"

    rows = await db.documents.find(q, {"_id": 0}).sort(sort_field, sort_order).skip(skip).limit(limit).to_list(limit)
    for r in rows:
        await _enrich_document(r)

    import math
    total_pages = math.ceil(total / limit) if limit > 0 else 1
    return {
        "data": rows,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
    }


@api_router.get("/documents/{doc_id}", response_model=Document)
async def get_document(doc_id: str):
    d = await db.documents.find_one({"id": doc_id}, {"_id": 0})
    if not d:
        raise HTTPException(404, "Document not found")
    await _enrich_document(d)
    return d


@api_router.post("/documents", response_model=Document)
async def create_document(data: DocumentIn):
    dt = await db.document_types.find_one({"id": data.doc_type_id}, {"_id": 0})
    if not dt:
        raise HTTPException(400, "Invalid document type")
    doc_number = (data.doc_number or "").strip() or await _next_document_number(dt)
    doc = {
        "id": _new_id(),
        "doc_type_id": dt["id"],
        "doc_type_name": dt["name"],
        "doc_number": doc_number,
        "document_date": data.document_date or _now(),
        "client_id": data.client_id or None,
        "client_name": "",
        "architect_id": data.architect_id or None,
        "architect_name": "",
        "plot_place": data.plot_place or "",
        "phase": data.phase or "",
        "number_field": data.number_field or "",
        "remark": data.remark or "",
        "contact_person": data.contact_person or "",
        "mobile": data.mobile or "",
        "other_comments": data.other_comments or "",
        "update_date": data.update_date or None,
        "archived": False,
        "created_at": _now(),
    }
    _stamp_edit(doc)
    await _enrich_document(doc)
    await db.documents.insert_one(doc.copy())
    return doc


@api_router.put("/documents/{doc_id}", response_model=Document)
async def update_document(doc_id: str, data: DocumentIn):
    existing = await db.documents.find_one({"id": doc_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Document not found")
    dt = await db.document_types.find_one({"id": data.doc_type_id}, {"_id": 0})
    if not dt:
        raise HTTPException(400, "Invalid document type")
    update = {
        "doc_type_id": dt["id"],
        "doc_type_name": dt["name"],
        "doc_number": (data.doc_number or existing.get("doc_number") or "").strip(),
        "document_date": data.document_date or existing.get("document_date"),
        "client_id": data.client_id or None,
        "architect_id": data.architect_id or None,
        "plot_place": data.plot_place or "",
        "phase": data.phase or "",
        "number_field": data.number_field or "",
        "remark": data.remark or "",
        "contact_person": data.contact_person or "",
        "mobile": data.mobile or "",
        "other_comments": data.other_comments or "",
        "update_date": data.update_date or existing.get("update_date"),
    }
    _stamp_edit(update)
    await db.documents.update_one({"id": doc_id}, {"$set": update})
    merged = {**existing, **update}
    await _enrich_document(merged)
    return merged


@api_router.delete("/documents/{doc_id}")
async def delete_document(doc_id: str):
    res = await db.documents.delete_one({"id": doc_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Document not found")
    return {"ok": True}


@api_router.post("/documents/{doc_id}/archive")
async def archive_document(doc_id: str):
    res = await db.documents.update_one({"id": doc_id}, {"$set": {"archived": True}})
    if res.matched_count == 0:
        raise HTTPException(404, "Document not found")
    return {"ok": True}


class ConfirmDocumentIn(BaseModel):
    project_id: Optional[str] = None
    audit_id: Optional[str] = None


class DocumentStatusIn(BaseModel):
    status: str  # one of: pending | confirmed | on_hold | cancelled
    project_id: Optional[str] = None
    audit_id: Optional[str] = None


_DOC_STATUSES = {"pending", "confirmed", "on_hold", "cancelled"}


async def _apply_document_status(doc_id: str, status: str, project_id: Optional[str], audit_id: Optional[str]) -> dict:
    if status not in _DOC_STATUSES:
        raise HTTPException(400, f"Invalid status. Use one of: {sorted(_DOC_STATUSES)}")
    existing = await db.documents.find_one({"id": doc_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Document not found")
    if project_id and audit_id:
        raise HTTPException(400, "Link to either a project OR an audit, not both")

    update: dict = {"status": status}
    is_confirmed = status == "confirmed"
    update["confirmed"] = is_confirmed
    update["confirmed_at"] = _now() if is_confirmed else None

    if status in ("on_hold", "cancelled", "pending"):
        # Clear links when status is not 'confirmed'
        update.update({
            "linked_project_id": None, "linked_project_code": "", "linked_project_name": "",
            "linked_audit_id": None, "linked_audit_code": "", "linked_audit_offer": "",
        })
    elif is_confirmed:
        if project_id:
            proj = await db.projects.find_one({"id": project_id}, {"_id": 0, "project_code": 1, "name": 1})
            if not proj:
                raise HTTPException(404, "Project not found")
            update.update({
                "linked_project_id": project_id,
                "linked_project_code": proj.get("project_code", ""),
                "linked_project_name": proj.get("name", ""),
                "linked_audit_id": None, "linked_audit_code": "", "linked_audit_offer": "",
            })
        elif audit_id:
            audit = await db.audits.find_one({"id": audit_id}, {"_id": 0, "audit_code": 1, "audit_offer": 1})
            if not audit:
                raise HTTPException(404, "Audit not found")
            update.update({
                "linked_audit_id": audit_id,
                "linked_audit_code": audit.get("audit_code", ""),
                "linked_audit_offer": audit.get("audit_offer", ""),
                "linked_project_id": None, "linked_project_code": "", "linked_project_name": "",
            })
        else:
            # Confirmed without link → clear both
            update.update({
                "linked_project_id": None, "linked_project_code": "", "linked_project_name": "",
                "linked_audit_id": None, "linked_audit_code": "", "linked_audit_offer": "",
            })
    _stamp_edit(update)
    await db.documents.update_one({"id": doc_id}, {"$set": update})
    return update


@api_router.post("/documents/{doc_id}/status")
async def set_document_status(doc_id: str, data: DocumentStatusIn):
    update = await _apply_document_status(doc_id, data.status, data.project_id, data.audit_id)
    return {"ok": True, **update}


@api_router.post("/documents/{doc_id}/confirm")
async def confirm_document(doc_id: str, data: ConfirmDocumentIn):
    """Backward-compat: confirm + optional link. Equivalent to status='confirmed'."""
    update = await _apply_document_status(doc_id, "confirmed", data.project_id, data.audit_id)
    return {"ok": True, **update}


@api_router.post("/documents/{doc_id}/unconfirm")
async def unconfirm_document(doc_id: str):
    """Backward-compat: reset to pending."""
    update = await _apply_document_status(doc_id, "pending", None, None)
    return {"ok": True, **update}


@api_router.post("/documents/{doc_id}/unarchive")
async def unarchive_document(doc_id: str):
    res = await db.documents.update_one({"id": doc_id}, {"$set": {"archived": False}})
    if res.matched_count == 0:
        raise HTTPException(404, "Document not found")
    return {"ok": True}


@api_router.get("/documents/{doc_id}/pdf")
async def document_pdf(doc_id: str):
    d = await db.documents.find_one({"id": doc_id}, {"_id": 0})
    if not d:
        raise HTTPException(404, "Document not found")
    await _enrich_document(d)

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    margin = 18 * mm

    # Branded header
    c.setFillColor(colors.HexColor("#0A2E1F"))
    c.rect(0, height - 28 * mm, width, 28 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Roboto-Bold", 16)
    c.drawString(margin, height - 14 * mm, "CREATOR RCC CONSULTANT LLP")
    c.setFont("Roboto", 8.5)
    c.drawString(margin, height - 20 * mm, "Structural Audits • RCC / Steel Design • PMC • Retrofitting")
    c.drawString(margin, height - 25 * mm, "Navi Mumbai • info@creatorconsultant.online")
    c.setFillColor(colors.HexColor("#10B981"))
    c.setFont("Roboto-Bold", 12)
    c.drawRightString(width - margin, height - 14 * mm, d.get("doc_type_name", "Document").upper())
    c.setFillColor(colors.white)
    c.setFont("Roboto-Bold", 10)
    c.drawRightString(width - margin, height - 20 * mm, d.get("doc_number", ""))

    y = height - 38 * mm
    c.setFillColor(colors.black)
    c.setFont("Roboto", 10)
    c.drawRightString(width - margin, y, f"Date: {(d.get('document_date') or _now())[:10]}")
    y -= 10 * mm

    # TO block
    c.setFont("Roboto-Bold", 10)
    c.drawString(margin, y, "TO,")
    y -= 5 * mm
    c.setFont("Roboto", 10)
    if d.get("client_name"):
        c.drawString(margin, y, d.get("client_name", "")); y -= 5 * mm
    if d.get("contact_person") and d.get("contact_person") != d.get("client_name"):
        c.drawString(margin, y, f"Kind Attn.: {d.get('contact_person')}"); y -= 5 * mm
    if d.get("plot_place"):
        c.drawString(margin, y, d.get("plot_place", "")); y -= 5 * mm
    if d.get("mobile"):
        c.drawString(margin, y, f"Mobile: {d.get('mobile')}"); y -= 5 * mm

    y -= 4 * mm
    c.setFont("Roboto-Bold", 12)
    c.setFillColor(colors.HexColor("#0A2E1F"))
    c.drawString(margin, y, f"Subject: {d.get('doc_type_name', 'Document')}")
    c.setFillColor(colors.black)
    y -= 8 * mm

    rows = [
        ("Location", d.get("phase")),
        ("Path of Folder", d.get("remark")),
        ("Other Comments", d.get("other_comments")),
    ]
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle("body", parent=styles["Normal"], fontName="Roboto", fontSize=10, leading=14)
    label_x = margin
    value_x = margin + 38 * mm
    for label, val in rows:
        if not val:
            continue
        c.setFont("Roboto-Bold", 10)
        c.drawString(label_x, y, f"{label}:")
        para = Paragraph(str(val).replace("<br>", "<br/>").replace("\n", "<br/>"), body_style)
        avail_w = width - value_x - margin
        w, h = para.wrap(avail_w, 100 * mm)
        para.drawOn(c, value_x, y - h + 11)
        y -= max(h + 3, 6 * mm)
        if y < 40 * mm:
            c.showPage(); y = height - margin

    y = max(y - 18 * mm, 40 * mm)
    c.setFont("Roboto", 10)
    c.drawString(margin, y, "For Creator RCC Consultant LLP")
    y -= 14 * mm
    c.drawString(margin, y, "____________________________")
    y -= 5 * mm
    c.setFont("Roboto-Bold", 10)
    c.drawString(margin, y, "Mr. Rutvij Patel")
    y -= 5 * mm
    c.setFont("Roboto", 8.5)
    c.drawString(margin, y, "Consulting Structural Engineer")

    c.showPage(); c.save()
    pdf_bytes = buf.getvalue(); buf.close()
    fname = f"{d.get('doc_number','document').replace('/', '_')}.pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )



# ---------------------- SITE VISIT (Engineer) ENDPOINTS ----------------------

DEFAULT_SV_TEMPLATES = [
    ("Column Inspection", "Column casting / reinforcement checks", [
        "Size of members as per drawing",
        "Reinforcement - Dia, No of bars",
        "Spacing between bars, LD, Alignment of bars",
        "Reinforcement - Rust free, dust free",
        "Clear cover to reinforcement",
        "Rods are tied properly with binding wire",
        "Ties spacing, alignment, hook bend 135°",
        "Concrete cube test result for last structural member",
    ]),
    ("Slab Inspection", "Slab casting / reinforcement checks", [
        "Size and thickness of slab as per drawing",
        "Reinforcement - Dia, No of bars",
        "Spacing between bars, Alignment",
        "Top & bottom bar cover",
        "Crank bar locations",
        "Chairs / spacers between layers",
        "Electrical conduit & plumbing sleeves in place",
        "Concrete cube test result for last structural member",
    ]),
    ("Beam Inspection", "Beam casting / reinforcement checks", [
        "Size of beam as per drawing",
        "Reinforcement - Dia, No of bars",
        "Stirrups spacing, alignment, hook bend 135°",
        "Clear cover to reinforcement",
        "Anchorage length (LD) at supports",
        "Lap length / position",
        "Concrete cube test result for last structural member",
    ]),
    ("Foundation Inspection", "Footing / raft / pile cap checks", [
        "Excavation level & soil bearing condition",
        "PCC laid and level checked",
        "Reinforcement - Dia, No, spacing as per drawing",
        "Clear cover all sides",
        "Dowel bars for columns properly tied",
        "Anti-termite treatment done",
        "Concrete cube test result for last structural member",
    ]),
    ("Waterproofing Inspection", "Waterproofing / membrane checks", [
        "Surface cleaned & primer applied",
        "Membrane laid as per spec",
        "Overlap and seam joints sealed",
        "Corners and outlets treated",
        "Protection screed laid",
        "Pond / water test done for 48 hours",
    ]),
]


async def _seed_sv_templates_if_missing():
    if await db.site_visit_templates.count_documents({}) > 0:
        return
    now = _now()
    docs = []
    for name, desc, items in DEFAULT_SV_TEMPLATES:
        docs.append({
            "id": _new_id(),
            "name": name,
            "description": desc,
            "checklist": items,
            "created_at": now,
        })
    if docs:
        await db.site_visit_templates.insert_many(docs)


async def _project_visit_no(project_id: Optional[str], visit_id: Optional[str] = None, created_at: Optional[str] = None) -> Optional[int]:
    """Per-project running number (1, 2, 3…). For legacy visits without one, derive from creation order and persist."""
    if not project_id:
        return None
    if visit_id:
        q = {"project_id": project_id, "id": {"$ne": visit_id}}
        if created_at:
            q["created_at"] = {"$lt": created_at}
        n = await db.site_visits.count_documents(q) + 1
        await db.site_visits.update_one({"id": visit_id}, {"$set": {"project_visit_no": n}})
        return n
    last = await db.site_visits.find({"project_id": project_id}, {"_id": 0, "project_visit_no": 1}).sort("project_visit_no", -1).limit(1).to_list(1)
    base = int((last[0] or {}).get("project_visit_no") or 0) if last else 0
    if base == 0:
        base = await db.site_visits.count_documents({"project_id": project_id})
    return base + 1


async def _next_visit_code() -> str:
    counter = await db.counters.find_one_and_update(
        {"_id": "site_visit"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    seq = (counter or {}).get("seq", 1)
    return f"SV-{seq:04d}"


# ----- Admin: edit the Site Visit number series (next visit code) -----
class SiteVisitSeqIn(BaseModel):
    next_seq: int = Field(..., ge=1, le=999999)


@api_router.get("/site-visits/series")
async def get_site_visit_series():
    """Return the next visit code that will be assigned. Admins only."""
    _deny_engineer()
    counter = await db.counters.find_one({"_id": "site_visit"}, {"_id": 0})
    current_seq = (counter or {}).get("seq", 0)
    next_seq = current_seq + 1
    return {
        "current_seq": current_seq,
        "next_seq": next_seq,
        "next_code": f"SV-{next_seq:04d}",
        "prefix": "SV",
    }


@api_router.put("/site-visits/series")
async def set_site_visit_series(body: SiteVisitSeqIn, user: dict = Depends(auth_module.get_current_user)):
    """Admin sets the NEXT visit code. e.g. next_seq=100 → next visit is SV-0100.
    Internally we set `counter.seq = next_seq - 1` so the next $inc returns
    `next_seq`. Refuses to overwrite if any existing visit already uses the
    proposed code (would collide)."""
    _deny_engineer()
    if user.get("role") != "admin":
        raise HTTPException(403, "Only admins can edit the visit number series")
    next_seq = int(body.next_seq)
    proposed = f"SV-{next_seq:04d}"
    if await db.site_visits.find_one({"visit_code": proposed}, {"_id": 1}):
        raise HTTPException(
            400,
            f"Cannot set next code to {proposed} — a site visit with this code already exists.",
        )
    await db.counters.update_one(
        {"_id": "site_visit"},
        {"$set": {"seq": next_seq - 1}},
        upsert=True,
    )
    return {"ok": True, "next_seq": next_seq, "next_code": proposed}


@api_router.get("/site-visit-templates", response_model=List[SiteVisitTemplate])
async def list_sv_templates():
    rows = await db.site_visit_templates.find({}, {"_id": 0}).sort("name", 1).to_list(500)
    return rows


@api_router.post("/site-visit-templates", response_model=SiteVisitTemplate)
async def create_sv_template(data: SiteVisitTemplateIn):
    doc = {
        "id": _new_id(),
        "name": data.name.strip(),
        "description": data.description or "",
        "checklist": [s.strip() for s in (data.checklist or []) if s.strip()],
        "created_at": _now(),
    }
    await db.site_visit_templates.insert_one(doc.copy())
    return doc


@api_router.put("/site-visit-templates/{tid}", response_model=SiteVisitTemplate)
async def update_sv_template(tid: str, data: SiteVisitTemplateIn):
    existing = await db.site_visit_templates.find_one({"id": tid}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Template not found")
    update = {
        "name": data.name.strip(),
        "description": data.description or "",
        "checklist": [s.strip() for s in (data.checklist or []) if s.strip()],
    }
    await db.site_visit_templates.update_one({"id": tid}, {"$set": update})
    return {**existing, **update}


@api_router.delete("/site-visit-templates/{tid}")
async def delete_sv_template(tid: str):
    res = await db.site_visit_templates.delete_one({"id": tid})
    if res.deleted_count == 0:
        raise HTTPException(404, "Template not found")
    return {"ok": True}


async def _enrich_site_visit(v: dict) -> dict:
    if v.get("project_id"):
        p = await db.projects.find_one({"id": v["project_id"]}, {"_id": 0, "project_code": 1, "name": 1, "site_location": 1, "client_name": 1})
        if p:
            v["project_code"] = p.get("project_code", "")
            v["project_name"] = p.get("name", "")
            # Auto-fill blanks from the linked project so historical visits also benefit
            if not v.get("customer"):
                v["customer"] = p.get("client_name", "")
            if not v.get("site_location"):
                v["site_location"] = p.get("site_location", "")
    return v


async def _log_sv_activity(visit_id: str, visit_code: str, action: str, detail: str = ""):
    """Append a site-visit activity event (parallel to project/audit activity)."""
    try:
        s = _current_user_stamp()
        await db.activity_log.insert_one({
            "id": _new_id(),
            "site_visit_id": visit_id,
            "site_visit_code": visit_code,
            "action": action,
            "detail": detail,
            "user_id": s["user_id"],
            "username": s["username"],
            "created_at": _now(),
        })
    except Exception as e:
        logger.error(f"sv activity log error: {e}")


async def _notify_user(user_id: str, message: str, related_task_id: str = "", title: str = "Task Assigned", url: str = "/tasks", ntype: str = "task"):
    """Create an in-app notification targeted at a specific user
    AND fire a Web Push to them if subscribed."""
    try:
        s = _current_user_stamp()
        await db.notifications.insert_one({
            "id": _new_id(),
            "type": ntype,
            "message": message,
            "target_role": None,
            "target_user_id": user_id,
            "related_task_id": related_task_id,
            "created_by_user_id": s["user_id"],
            "created_by_username": s["username"],
            "read_by": [],
            "created_at": _now(),
        })
    except Exception as e:
        logger.error(f"notify user error: {e}")

    try:
        await _push_to_user(user_id, {
            "title": title,
            "body": message[:160],
            "url": url,
            "tag": f"task-{related_task_id}",
        })
    except Exception as e:
        logger.error(f"push to user error: {e}")


async def _notify_admins(message: str, related_visit_id: str = "", related_visit_code: str = ""):
    """Create an in-app notification targeted at all users with role=admin
    AND fire a Web Push to any admins who've subscribed on this/another device."""
    try:
        s = _current_user_stamp()
        await db.notifications.insert_one({
            "id": _new_id(),
            "type": "site_visit",
            "message": message,
            "target_role": "admin",
            "target_user_id": None,
            "related_visit_id": related_visit_id,
            "related_visit_code": related_visit_code,
            "created_by_user_id": s["user_id"],
            "created_by_username": s["username"],
            "read_by": [],          # list of user_ids who have dismissed it
            "created_at": _now(),
        })
    except Exception as e:
        logger.error(f"notify error: {e}")

    # Fire-and-forget web push (subscribed admin devices)
    try:
        await _push_to_admins({
            "title": "New site visit submitted",
            "body": message[:160],
            "url": f"/site-visits/{related_visit_id}" if related_visit_id else "/site-visits",
            "tag": f"site-visit-{related_visit_id or 'general'}",
        })
    except Exception as e:
        logger.error(f"push to admins error: {e}")


@api_router.get("/site-visits/{vid}/activity")
async def list_sv_activity(vid: str):
    """Note: this declaration sits BEFORE the catch-all /site-visits/{vid} GET (further below)
    so FastAPI matches it first."""
    items = await db.activity_log.find({"site_visit_id": vid}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items


@api_router.post("/site-visits/{vid}/pin")
async def pin_site_visit(vid: str, body: dict = None):
    """Toggle the 'pinned' flag on a site visit. A project can have multiple pinned visits;
    the project page surfaces them as a compact 'Key Inspections' strip at the top."""
    pin_val = bool((body or {}).get("pinned", True))
    existing = await db.site_visits.find_one({"id": vid}, {"_id": 0, "visit_code": 1})
    if not existing:
        raise HTTPException(404, "Site visit not found")
    await db.site_visits.update_one({"id": vid}, {"$set": {"is_pinned": pin_val}})
    await _log_sv_activity(vid, existing.get("visit_code", ""), "PINNED" if pin_val else "UNPINNED", "")
    return {"ok": True, "is_pinned": pin_val}


@api_router.get("/site-visits/export/excel")
async def export_site_visits_excel(
    month: Optional[str] = None,        # YYYY-MM
    engineer_id: Optional[str] = None,
    project_id: Optional[str] = None,
):
    """Excel export of site visits. Optional filters: month=YYYY-MM, engineer_id, project_id.
    Two sheets: 'Visits' (one row per visit) + 'By Engineer' (count + non-compliant items).
    Must be declared BEFORE /site-visits/{vid} GET so the static path takes precedence."""
    q: dict = {}
    if project_id:
        q["project_id"] = project_id
    if engineer_id:
        q["created_by_user_id"] = engineer_id
    # Scope engineer to their own visits
    user = get_current_user_safe()
    if user and user.get("role") in ("engineer", "draftsman"):
        q["created_by_user_id"] = user["id"]
    rows = await db.site_visits.find(q, {"_id": 0, "photos": 0, "engineer_signature": 0, "site_person_signature": 0}).sort("created_at", -1).to_list(5000)
    for r in rows:
        await _enrich_site_visit(r)

    if month:
        rows = [r for r in rows if (r.get("visit_date") or r.get("created_at") or "").startswith(month)]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Visits"
    headers = ["Code", "Date", "Inspection", "Template", "Project", "Customer", "Site Location", "Job No", "DRG No", "Rev", "Engineer", "Status", "GPS", "Yes", "No", "N/A", "Observations"]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0A2E1F")
        c.alignment = Alignment(horizontal="center", vertical="center")

    per_eng: dict = {}  # engineer_name -> {count, non_compliant, last_date}
    for r in rows:
        cl = r.get("checklist") or []
        y = sum(1 for c in cl if (c.get("compliance") or "").lower() == "yes")
        n = sum(1 for c in cl if (c.get("compliance") or "").lower() == "no")
        na = sum(1 for c in cl if (c.get("compliance") or "").lower() == "na")
        eng = (r.get("engineer_name") or r.get("created_by_username") or "—")
        ws.append([
            r.get("visit_code", ""),
            (r.get("visit_date") or "")[:10],
            r.get("inspection_title", ""),
            r.get("template_name", ""),
            f"{r.get('project_code','')} {r.get('project_name','')}".strip(),
            r.get("customer", ""),
            r.get("site_location", "") or r.get("plot_no", ""),
            r.get("job_no", ""),
            r.get("drg_no", ""),
            r.get("revision", ""),
            eng,
            r.get("status", "submitted"),
            f"{r.get('latitude'):.6f}, {r.get('longitude'):.6f}" if (r.get("latitude") is not None and r.get("longitude") is not None) else "",
            y, n, na,
            "\n".join(r.get("observations") or []),
        ])
        agg = per_eng.setdefault(eng, {"count": 0, "non_compliant": 0, "last": ""})
        agg["count"] += 1
        agg["non_compliant"] += n
        d = (r.get("visit_date") or "")[:10]
        if d and (not agg["last"] or d > agg["last"]):
            agg["last"] = d

    for col_idx in range(1, len(headers) + 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = 18

    ws2 = wb.create_sheet("By Engineer")
    ws2.append(["Engineer", "Visits", "Non-compliant items", "Last visit date"])
    for c in ws2[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="0A2E1F")
    for eng, agg in sorted(per_eng.items(), key=lambda x: -x[1]["count"]):
        ws2.append([eng, agg["count"], agg["non_compliant"], agg["last"]])
    for col_idx in range(1, 5):
        ws2.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = 24

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = f"site-visits-{month or 'all'}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@api_router.get("/site-visits/paginated", response_model=PaginatedSiteVisits)
async def list_site_visits_paginated(
    page: int = 1,
    limit: int = 25,
    status: Optional[str] = None,
    search: Optional[str] = None,
    mine: Optional[bool] = False,
    project_id: Optional[str] = None,
    engineer_id: Optional[str] = None,
    month: Optional[str] = None,
    unlinked: Optional[bool] = False,
):
    q: dict = {}
    if project_id:
        q["project_id"] = project_id
    elif unlinked:
        # Visits saved without a Linked Project (they never show on a project page)
        q["project_id"] = {"$in": [None, ""]}
    if mine:
        user = get_current_user_safe()
        if user:
            q["created_by_user_id"] = user["id"]
    elif engineer_id:
        q["created_by_user_id"] = engineer_id
    if month and len(month) == 7:
        q["$and"] = [{"$or": [{"visit_date": {"$regex": f"^{month}"}}, {"visit_date": {"$in": [None, ""]}, "created_at": {"$regex": f"^{month}"}}]}]
    if status:
        q["status"] = status.lower()
    if search:
        rx = {"$regex": search.strip(), "$options": "i"}
        q["$or"] = [
            {"visit_code": rx},
            {"inspection_title": rx},
            {"job_no": rx},
            {"customer": rx},
            {"plot_no": rx},
            {"project_code": rx},
        ]
    total = await db.site_visits.count_documents(q)
    skip = (page - 1) * limit
    rows = await db.site_visits.find(
        q, {"_id": 0, "photos": 0, "engineer_signature": 0, "site_person_signature": 0}
    ).sort("created_at", -1).skip(skip).limit(limit).to_list(limit)
    for r in rows:
        await _enrich_site_visit(r)
    return {"data": rows, "total": total}

@api_router.get("/site-visits/caption-suggestions")
async def site_visit_caption_suggestions(limit: int = 30):
    """Distinct photo captions used before, most frequent first."""
    pipeline = [
        {"$unwind": "$photos"},
        {"$match": {"photos.caption": {"$type": "string", "$ne": ""}}},
        {"$project": {"cap": {"$trim": {"input": "$photos.caption"}}, "ts": {"$ifNull": ["$updated_at", "$created_at"]}}},
        {"$match": {"cap": {"$ne": ""}}},
        {"$group": {"_id": {"$toLower": "$cap"}, "caption": {"$first": "$cap"}, "n": {"$sum": 1}, "last": {"$max": "$ts"}}},
        {"$sort": {"n": -1, "last": -1}},
        {"$limit": max(1, min(limit, 100))},
    ]
    rows = await db.site_visits.aggregate(pipeline).to_list(length=None)
    return {"captions": [r["caption"] for r in rows]}



@api_router.get("/site-visits", response_model=List[SiteVisit])
async def list_site_visits(project_id: Optional[str] = None, mine: Optional[bool] = False, search: Optional[str] = None):
    q: dict = {}
    if project_id: q["project_id"] = project_id
    if mine:
        user = get_current_user_safe()
        if user: q["created_by_user_id"] = user["id"]
    if search:
        rx = {"$regex": search, "$options": "i"}
        q["$or"] = [{"visit_code": rx}, {"inspection_title": rx}, {"job_no": rx}, {"customer": rx}, {"plot_no": rx}, {"project_code": rx}]
    rows = await db.site_visits.find(q, {"_id": 0, "photos": 0, "engineer_signature": 0, "site_person_signature": 0}).sort("created_at", -1).to_list(2000)
    for r in rows:
        await _enrich_site_visit(r)
    return rows


@api_router.get("/site-visits/{vid}", response_model=SiteVisit)
async def get_site_visit(vid: str):
    v = await db.site_visits.find_one({"id": vid}, {"_id": 0})
    if not v:
        raise HTTPException(404, "Site visit not found")
    # Lazy-mint a public_token for legacy visits created before tokens existed.
    # This token powers the WhatsApp share + mobile-friendly PDF download.
    if not v.get("public_token"):
        tok = secrets.token_urlsafe(20)
        await db.site_visits.update_one({"id": vid}, {"$set": {"public_token": tok}})
        v["public_token"] = tok
    await _enrich_site_visit(v)
    return v


async def _project_id_for_job_no(job_no: Optional[str]) -> Optional[str]:
    """Project id for a typed job no., only when exactly one project has that job no. or name."""
    import re
    jn = str(job_no or "").strip()
    if not jn:
        return None
    rx = {"$regex": "^\\s*" + re.escape(jn) + "\\s*$", "$options": "i"}
    rows = await db.projects.find(
        {"$or": [{"job_no": rx}, {"name": rx}]},
        {"_id": 0, "id": 1},
    ).limit(2).to_list(2)
    return rows[0]["id"] if len(rows) == 1 and rows[0].get("id") else None


@api_router.post("/site-visits", response_model=SiteVisit)
async def create_site_visit(data: SiteVisitIn):
    user = get_current_user_safe() or {}
    # Link the project automatically when only a job no. was typed and it matches one project
    if not data.project_id:
        data.project_id = await _project_id_for_job_no(data.job_no)
    doc = {
        "id": _new_id(),
        "visit_code": await _next_visit_code(),
        "project_visit_no": await _project_visit_no(data.project_id or None),
        "template_id": data.template_id or None,
        "template_name": data.template_name or "",
        "job_no": data.job_no or "",
        "project_id": data.project_id or None,
        "project_code": "",
        "project_name": "",
        "inspection_title": data.inspection_title or "",
        "visit_date": data.visit_date or _now(),
        "customer": data.customer or "",
        "plot_no": data.plot_no or "",
        "site_location": data.site_location or "",
        "drg_no": data.drg_no or "",
        "revision": data.revision or "",
        "latitude": data.latitude,
        "longitude": data.longitude,
        "geo_accuracy": data.geo_accuracy,
        "checklist": [ci.model_dump() for ci in (data.checklist or [])],
        "observations": [o for o in (data.observations or []) if o.strip()],
        "photos": [p.model_dump() for p in (data.photos or [])],
        "engineer_name": data.engineer_name or user.get("username", ""),
        "engineer_signature": data.engineer_signature or "",
        "site_person_name": data.site_person_name or "",
        "site_person_phone": data.site_person_phone or "",
        "site_person_signature": data.site_person_signature or "",
        "status": data.status or "submitted",
        "public_token": secrets.token_urlsafe(20),
        "created_by_user_id": user.get("id"),
        "created_by_username": user.get("username", ""),
        "created_at": _now(),
    }
    _stamp_edit(doc)
    await _enrich_site_visit(doc)
    await db.site_visits.insert_one(doc.copy())
    await _log_sv_activity(doc["id"], doc["visit_code"], "VISIT CREATED", doc.get("inspection_title", ""))
    if doc.get("status") == "submitted" and (user.get("role") or "") != "admin":
        eng_name = user.get("username") or doc.get("engineer_name") or "engineer"
        proj = f" — {doc.get('project_code')}" if doc.get("project_code") else ""
        await _notify_admins(
            f"{eng_name} submitted site visit {doc['visit_code']}{proj}: {doc.get('inspection_title','')}",
            related_visit_id=doc["id"],
            related_visit_code=doc["visit_code"],
        )
    return doc


@api_router.put("/site-visits/{vid}", response_model=SiteVisit)
async def update_site_visit(vid: str, data: SiteVisitIn):
    existing = await db.site_visits.find_one({"id": vid}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Site visit not found")
    # Link the project automatically when only a job no. was typed and it matches one project
    if not data.project_id:
        data.project_id = await _project_id_for_job_no(data.job_no)
    update = {
        "template_id": data.template_id or existing.get("template_id"),
        "template_name": data.template_name or existing.get("template_name", ""),
        "job_no": data.job_no or "",
        "project_id": data.project_id or None,
        "inspection_title": data.inspection_title or existing.get("inspection_title", ""),
        "visit_date": data.visit_date or existing.get("visit_date"),
        "customer": data.customer or "",
        "plot_no": data.plot_no or "",
        "site_location": data.site_location or existing.get("site_location", ""),
        "drg_no": data.drg_no or "",
        "revision": data.revision or "",
        "latitude": data.latitude if data.latitude is not None else existing.get("latitude"),
        "longitude": data.longitude if data.longitude is not None else existing.get("longitude"),
        "geo_accuracy": data.geo_accuracy if data.geo_accuracy is not None else existing.get("geo_accuracy"),
        "checklist": [ci.model_dump() for ci in (data.checklist or [])],
        "observations": [o for o in (data.observations or []) if o.strip()],
        "photos": [p.model_dump() for p in (data.photos or [])],
        "engineer_name": data.engineer_name or existing.get("engineer_name", ""),
        "engineer_signature": data.engineer_signature or existing.get("engineer_signature", ""),
        "site_person_name": data.site_person_name or existing.get("site_person_name", ""),
        "site_person_phone": data.site_person_phone or existing.get("site_person_phone", ""),
        "site_person_signature": data.site_person_signature or existing.get("site_person_signature", ""),
        "status": data.status or existing.get("status", "submitted"),
    }
    # Give the visit a running number in its new project when the project link changes
    if (update["project_id"] or None) != (existing.get("project_id") or None):
        update["project_visit_no"] = await _project_visit_no(update["project_id"]) if update["project_id"] else None
    _stamp_edit(update)
    await db.site_visits.update_one({"id": vid}, {"$set": update})
    merged = {**existing, **update}
    await _enrich_site_visit(merged)
    # Activity: distinguish a "status change" from a plain edit
    user = get_current_user_safe() or {}
    prev_status = existing.get("status", "submitted")
    new_status = update.get("status", prev_status)
    if prev_status != new_status:
        await _log_sv_activity(vid, merged.get("visit_code", ""), "STATUS CHANGED", f"{prev_status} → {new_status}")
        if new_status == "submitted" and (user.get("role") or "") != "admin":
            eng_name = user.get("username") or merged.get("engineer_name") or "engineer"
            proj = f" — {merged.get('project_code')}" if merged.get("project_code") else ""
            await _notify_admins(
                f"{eng_name} submitted site visit {merged.get('visit_code','')}{proj}: {merged.get('inspection_title','')}",
                related_visit_id=vid,
                related_visit_code=merged.get("visit_code", ""),
            )
    else:
        await _log_sv_activity(vid, merged.get("visit_code", ""), "VISIT UPDATED", "")
    return merged


@api_router.delete("/site-visits/{vid}")
async def delete_site_visit(vid: str):
    existing = await db.site_visits.find_one({"id": vid}, {"_id": 0, "visit_code": 1})
    if not existing:
        raise HTTPException(404, "Site visit not found")
    # Log activity BEFORE the delete so the audit trail mirrors what happened
    await _log_sv_activity(vid, existing.get("visit_code", ""), "VISIT DELETED", "")
    # Cascade: remove any notifications referencing this visit so admins
    # don't get dead links in their feed
    try:
        await db.notifications.delete_many({"related_visit_id": vid})
    except Exception:
        pass
    await db.site_visits.delete_one({"id": vid})
    return {"ok": True}


def _base64_image_from_data_url(data_url: str) -> Optional[io.BytesIO]:
    if not data_url or "," not in data_url:
        return None
    try:
        b64 = data_url.split(",", 1)[1]
        return io.BytesIO(base64.b64decode(b64))
    except Exception:
        return None


# Site-visit upload storage (mounted at /api/uploads)
UPLOAD_ROOT = Path(os.environ.get("UPLOAD_DIR", str(ROOT_DIR / "uploads")))
SITE_VISIT_UPLOAD_DIR = UPLOAD_ROOT / "site-visits"
SITE_VISIT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

_photo_bucket = None
_receipt_bucket = None

# ---------- Letterhead overlay (Creator Consultant branded PDF background) ----------
# The PDF at /app/backend/assets/letterhead.pdf is rendered as a background on
# every site-visit report page. Drawn body content sits on top.
LETTERHEAD_PATH = ROOT_DIR / "assets" / "letterhead.pdf"
_letterhead_reader: Optional[pypdf.PdfReader] = None
try:
    if LETTERHEAD_PATH.exists():
        _letterhead_reader = pypdf.PdfReader(str(LETTERHEAD_PATH))
        print(f"[startup] Letterhead loaded ({len(_letterhead_reader.pages)} page) from {LETTERHEAD_PATH}")
except Exception as _e:
    print(f"[startup] Could not load letterhead PDF: {_e}")
    _letterhead_reader = None


def _apply_letterhead(pdf_bytes: bytes) -> bytes:
    """Stamp the Creator Consultant letterhead UNDER every page of `pdf_bytes`.
    If the letterhead is missing or merging fails, returns the input unchanged.
    The letterhead page is scaled to match each content page's media box, so
    Letter-size letterhead works under A4 content (and vice versa).

    NOTE: We re-open the letterhead PDF fresh on every call and use
    `add_blank_page` + `merge_transformed_page` + `merge_page` instead of
    `deepcopy(template)`. PyPDF PageObjects share IndirectObject references
    with their parent reader; `copy.deepcopy` does NOT fully decouple them,
    so reusing a deepcopy across iterations causes content streams to bleed
    together into a single page in the output (every page's content stacked
    on top of each other under one letterhead).
    """
    if not LETTERHEAD_PATH.exists():
        return pdf_bytes
    try:
        from pypdf import PdfReader, PdfWriter, Transformation
        src = PdfReader(io.BytesIO(pdf_bytes))
        lh_reader = PdfReader(str(LETTERHEAD_PATH))
        if not lh_reader.pages:
            return pdf_bytes
        lh_template = lh_reader.pages[0]
        lh_w = float(lh_template.mediabox.width)
        lh_h = float(lh_template.mediabox.height)
        writer = PdfWriter()
        for page in src.pages:
            pw = float(page.mediabox.width)
            ph = float(page.mediabox.height)
            # Fresh, independent page for this iteration
            new_page = writer.add_blank_page(width=pw, height=ph)
            # Layer 1 — letterhead at the bottom (scaled to fit)
            sx = pw / lh_w
            sy = ph / lh_h
            new_page.merge_transformed_page(
                lh_template, Transformation().scale(sx=sx, sy=sy),
            )
            # Layer 2 — site visit content on top
            new_page.merge_page(page)
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()
    except Exception as e:
        print(f"[pdf] Letterhead overlay failed, returning unstamped PDF: {e}")
        return pdf_bytes


def _photo_to_image_reader(p: dict) -> Optional[ImageReader]:
    """Resolve a SiteVisitPhoto dict to a reportlab ImageReader.
    Supports base64 data_url, on-disk legacy file, or GridFS-stored bytes."""
    if p.get("data_url"):
        bio = _base64_image_from_data_url(p["data_url"])
        if bio:
            try:
                return ImageReader(bio)
            except Exception:
                return None
    url = p.get("url") or ""
    if url:
        # url is /api/uploads/site-visits/<fname>. Try disk first (legacy),
        # then fall back to GridFS using the filename as the GridFS filename.
        fname = url.rsplit("/", 1)[-1]
        fpath = SITE_VISIT_UPLOAD_DIR / fname
        if fpath.exists():
            try:
                return ImageReader(str(fpath))
            except Exception:
                pass
        # GridFS fallback — we have to read synchronously for ReportLab so we
        # spawn a small async helper from the surrounding (already-async) PDF
        # builder. This branch is exercised by `_render_visit_pdf` which calls
        # `await _load_photo_bytes(url)` upstream and stuffs the bytes back
        # into the photo dict before calling us. So here we just bail.
    return None


async def _load_photo_bytes(url: str) -> Optional[bytes]:
    """Download an image's raw bytes for the PDF builder. Tries base64 data URIs,
    disk folders (test-images, site-visits, item-images, general), decoding .b64 if needed,
    GridFS by filename, and remote URLs."""
    if not url:
        return None
    url_str = str(url).strip()
    if url_str.startswith("data:"):
        try:
            _, b64_str = url_str.split(",", 1)
            return base64.b64decode(b64_str.strip())
        except Exception:
            return None

    clean_url = url_str.split("?")[0].split("#")[0]
    fname = clean_url.rsplit("/", 1)[-1]
    if not fname:
        return None

    folders_to_check = [
        TEST_IMAGE_UPLOAD_DIR,
        SITE_VISIT_UPLOAD_DIR,
        ITEM_IMAGE_UPLOAD_DIR,
        UPLOAD_ROOT / "general",
        UPLOAD_ROOT / "test-images",
        UPLOAD_ROOT / "item-images",
        UPLOAD_ROOT / "site-visits",
        ROOT_DIR / "uploads" / "test-images",
        ROOT_DIR / "uploads" / "item-images",
        ROOT_DIR / "uploads" / "site-visits",
        ROOT_DIR / "uploads" / "general"
    ]

    for folder in folders_to_check:
        fpath = folder / fname
        if fpath.exists():
            try:
                raw = fpath.read_bytes()
                if fpath.suffix.lower() == '.b64':
                    b64_content = raw.decode('utf-8', errors='ignore')
                    if ',' in b64_content and b64_content.startswith('data:'):
                        _, b64_str = b64_content.split(',', 1)
                    else:
                        b64_str = b64_content
                    return base64.b64decode(b64_str.strip())
                return raw
            except Exception:
                pass

    if _photo_bucket:
        try:
            stream = await _photo_bucket.open_download_stream_by_name(fname)
            try:
                raw = await stream.read()
                if fname.lower().endswith('.b64'):
                    b64_content = raw.decode('utf-8', errors='ignore')
                    if ',' in b64_content and b64_content.startswith('data:'):
                        _, b64_str = b64_content.split(',', 1)
                    else:
                        b64_str = b64_content
                    return base64.b64decode(b64_str.strip())
                return raw
            finally:
                try:
                    stream.close()
                except Exception:
                    pass
        except Exception:
            pass

    if url_str.startswith("http://") or url_str.startswith("https://"):
        try:
            import httpx
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url_str)
                if resp.status_code == 200:
                    raw = resp.content
                    if fname.lower().endswith('.b64'):
                        b64_content = raw.decode('utf-8', errors='ignore')
                        if ',' in b64_content and b64_content.startswith('data:'):
                            _, b64_str = b64_content.split(',', 1)
                        else:
                            b64_str = b64_content
                        return base64.b64decode(b64_str.strip())
                    return raw
        except Exception:
            pass

    return None


@api_router.post("/site-visits/uploads")
async def upload_site_visit_photo(file: UploadFile = File(...)):
    """Accept a single image file from the engineer's phone, store the bytes in
    MongoDB GridFS (so they survive container redeploys on Kubernetes), and
    return the canonical URL `/api/uploads/site-visits/<filename>` that the
    frontend can later <img src=...>."""
    if not file.filename:
        raise HTTPException(400, "Missing filename")
    ext = (file.filename.rsplit(".", 1)[-1] or "jpg").lower()
    if ext not in {"jpg", "jpeg", "png", "webp", "heic", "heif", "gif"}:
        raise HTTPException(400, "Only image files are allowed")
    fname = f"{secrets.token_urlsafe(16)}.{ext}"
    content_type = file.content_type or f"image/{ 'jpeg' if ext == 'jpg' else ext }"
    data = await file.read()
    if not data:
        raise HTTPException(400, "Empty upload")
    # Persist in GridFS keyed by filename. We always write a fresh doc per
    # upload so retries don't clobber each other.
    await _photo_bucket.upload_from_stream(
        fname, io.BytesIO(data), metadata={"content_type": content_type},
    )
    return {"url": f"/api/uploads/site-visits/{fname}", "filename": fname}


@auth_public_router.get("/uploads/site-visits/{filename}")
async def serve_site_visit_photo(filename: str):
    """Stream a site-visit photo back to the browser. Looks in GridFS first
    (where new uploads live), then falls back to the legacy on-disk path."""
    # GridFS lookup by filename — `open_download_stream_by_name` always picks
    # the most recently uploaded revision if duplicates exist.
    try:
        stream = await _photo_bucket.open_download_stream_by_name(filename)
        ct = (getattr(stream, "metadata", None) or {}).get("content_type") or "image/jpeg"

        async def gen():
            try:
                while True:
                    chunk = await stream.readchunk()
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        return StreamingResponse(
            gen(),
            media_type=ct,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )
    except Exception:
        pass
    # Legacy: file may still exist on disk (older preview uploads)
    fpath = SITE_VISIT_UPLOAD_DIR / filename
    if fpath.exists() and fpath.is_file():
        ext = filename.rsplit(".", 1)[-1].lower()
        ct = f"image/{ 'jpeg' if ext == 'jpg' else ext }"
        return StreamingResponse(
            iter([fpath.read_bytes()]),
            media_type=ct,
            headers={"Cache-Control": "public, max-age=31536000, immutable"},
        )
    raise HTTPException(404, "Photo not found")


@api_router.delete("/site-visits/uploads/{filename}")
async def delete_site_visit_upload(filename: str):
    # Disk (legacy)
    fpath = SITE_VISIT_UPLOAD_DIR / filename
    if fpath.exists() and fpath.is_file():
        try:
            fpath.unlink()
        except Exception:
            pass
    # GridFS — delete all matching docs
    try:
        async for grid_doc in _photo_bucket.find({"filename": filename}):
            try:
                await _photo_bucket.delete(grid_doc._id)
            except Exception:
                pass
    except Exception:
        pass
    return {"ok": True}


# ---------------------- NOTIFICATIONS (in-app feed) ----------------------

def _user_can_see_notification(user: dict, n: dict) -> bool:
    if not user:
        return False
    if n.get("target_user_id") and n["target_user_id"] == user.get("id"):
        return True
    if n.get("target_role") and n["target_role"] == user.get("role"):
        return True
    return False


@api_router.get("/notifications")
async def list_notifications(limit: int = 25, unread_only: bool = False):
    user = get_current_user_safe() or {}
    # Pull anything targeted at this user OR their role; sort newest first
    q = {"$or": [
        {"target_user_id": user.get("id")},
        {"target_role": user.get("role")},
    ]}
    rows = await db.notifications.find(q, {"_id": 0}).sort("created_at", -1).to_list(limit * 4)
    out = []
    for n in rows:
        if not _user_can_see_notification(user, n):
            continue
        n["is_read"] = user.get("id") in (n.get("read_by") or [])
        if unread_only and n["is_read"]:
            continue
        out.append(n)
        if len(out) >= limit:
            break
    unread = sum(1 for n in out if not n["is_read"])
    return {"items": out, "unread": unread}


@api_router.post("/notifications/{nid}/read")
async def mark_notification_read(nid: str):
    user = get_current_user_safe() or {}
    if not user.get("id"):
        raise HTTPException(401, "Not authenticated")
    await db.notifications.update_one(
        {"id": nid},
        {"$addToSet": {"read_by": user["id"]}},
    )
    return {"ok": True}


@api_router.post("/notifications/read-all")
async def mark_all_notifications_read():
    user = get_current_user_safe() or {}
    if not user.get("id"):
        raise HTTPException(401, "Not authenticated")
    q = {"$or": [
        {"target_user_id": user.get("id")},
        {"target_role": user.get("role")},
    ]}
    await db.notifications.update_many(q, {"$addToSet": {"read_by": user["id"]}})
    return {"ok": True}


# ---------------------- WEB PUSH (VAPID + service worker) ----------------------

_VAPID_CACHE: dict = {"public": "", "private_pem": "", "private_raw_b64": "", "claims_email": "mailto:admin@creatorconsultant.online"}


def _vapid_generate_keypair() -> tuple[str, str, str]:
    """Generate a fresh VAPID P-256 keypair. Returns (public_b64url, private_pem, private_raw_b64url).
    pywebpush 2.x wants the *raw 32-byte private* in base64url (not the PEM), so we cache both."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization
    key = ec.generate_private_key(ec.SECP256R1())
    private_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()
    nums = key.public_key().public_numbers()
    raw_pub = b"\x04" + nums.x.to_bytes(32, "big") + nums.y.to_bytes(32, "big")
    public_b64 = base64.urlsafe_b64encode(raw_pub).decode().rstrip("=")
    raw_priv = key.private_numbers().private_value.to_bytes(32, "big")
    private_raw_b64 = base64.urlsafe_b64encode(raw_priv).decode().rstrip("=")
    return public_b64, private_pem, private_raw_b64


async def _ensure_vapid_keys():
    """Persist VAPID keys in app_settings; auto-generate once on first run."""
    doc = await db.app_settings.find_one({"id": "vapid"}, {"_id": 0})
    if doc and doc.get("public") and doc.get("private_pem") and doc.get("private_raw_b64"):
        _VAPID_CACHE.update(doc)
        logger.info("VAPID keys loaded from db")
        return
    public, private_pem, private_raw_b64 = _vapid_generate_keypair()
    doc = {
        "id": "vapid",
        "public": public,
        "private_pem": private_pem,
        "private_raw_b64": private_raw_b64,
        "claims_email": "mailto:admin@creatorconsultant.online",
        "created_at": _now(),
    }
    await db.app_settings.update_one({"id": "vapid"}, {"$set": doc}, upsert=True)
    _VAPID_CACHE.update(doc)
    logger.info("VAPID keypair generated and stored")


async def _send_web_push(subscription: dict, payload: dict) -> bool:
    """Send a single web push. Returns True on success, False otherwise.
    Deletes the subscription row if the endpoint returns 404/410 (subscription gone)."""
    priv = _VAPID_CACHE.get("private_raw_b64")
    if not priv:
        return False
    from pywebpush import webpush, WebPushException
    import json as _json
    try:
        webpush(
            subscription_info={
                "endpoint": subscription["endpoint"],
                "keys": subscription["keys"],
            },
            data=_json.dumps(payload),
            vapid_private_key=priv,
            vapid_claims={"sub": _VAPID_CACHE.get("claims_email", "mailto:admin@example.com")},
            ttl=86400,
        )
        return True
    except WebPushException as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        if code in (404, 410):
            try:
                await db.push_subscriptions.delete_one({"endpoint": subscription["endpoint"]})
                logger.info(f"Pruned dead push subscription (HTTP {code}): {subscription['endpoint'][:60]}…")
            except Exception as ce:
                logger.error(f"failed to prune dead sub: {ce}")
            return False
        logger.error(f"web push send failed (HTTP {code}): {e}")
        return False
    except Exception as e:
        logger.error(f"web push send failed: {e}")
        return False


async def _push_to_admins(payload: dict):
    """Broadcast a Web Push payload to every admin's active subscription(s)."""
    admin_ids = [u["id"] async for u in db.users.find({"role": "admin"}, {"_id": 0, "id": 1})]
    if not admin_ids:
        return 0
    subs = await db.push_subscriptions.find({"user_id": {"$in": admin_ids}}, {"_id": 0}).to_list(500)
    sent = 0
    for sub in subs:
        ok = await _send_web_push(sub, payload)
        if ok:
            sent += 1
    return sent

async def _push_to_user(user_id: str, payload: dict):
    """Send a Web Push payload to a specific user's active subscription(s)."""
    subs = await db.push_subscriptions.find({"user_id": user_id}, {"_id": 0}).to_list(100)
    sent = 0
    for sub in subs:
        if await _send_web_push(sub, payload):
            sent += 1
    return sent


@api_router.get("/push/vapid-public")
async def get_vapid_public():
    if not _VAPID_CACHE.get("public"):
        await _ensure_vapid_keys()
    return {"public_key": _VAPID_CACHE.get("public", "")}


class PushSubscriptionIn(BaseModel):
    endpoint: str
    keys: dict  # {p256dh, auth}
    expirationTime: Optional[int] = None


@api_router.post("/push/subscribe")
async def push_subscribe(body: PushSubscriptionIn):
    user = get_current_user_safe() or {}
    if not user.get("id"):
        raise HTTPException(401, "Not authenticated")
    doc = {
        "id": _new_id(),
        "user_id": user["id"],
        "username": user.get("username", ""),
        "role": user.get("role", ""),
        "endpoint": body.endpoint,
        "keys": body.keys,
        "expiration_time": body.expirationTime,
        "user_agent": "",
        "created_at": _now(),
    }
    # Upsert by endpoint so the same browser doesn't pile up duplicates
    await db.push_subscriptions.update_one(
        {"endpoint": body.endpoint},
        {"$set": doc},
        upsert=True,
    )
    return {"ok": True}


@api_router.post("/push/unsubscribe")
async def push_unsubscribe(body: dict):
    endpoint = body.get("endpoint")
    if not endpoint:
        raise HTTPException(400, "Missing endpoint")
    await db.push_subscriptions.delete_one({"endpoint": endpoint})
    return {"ok": True}


@api_router.get("/push/status")
async def push_status():
    """Returns whether the current user has any active subscription on this account."""
    user = get_current_user_safe() or {}
    if not user.get("id"):
        raise HTTPException(401, "Not authenticated")
    count = await db.push_subscriptions.count_documents({"user_id": user["id"]})
    return {"subscribed": count > 0, "count": count}


@api_router.post("/push/test")
async def push_test():
    user = get_current_user_safe() or {}
    if not user.get("id"):
        raise HTTPException(401, "Not authenticated")
    subs = await db.push_subscriptions.find({"user_id": user["id"]}, {"_id": 0}).to_list(50)
    if not subs:
        raise HTTPException(400, "You have no active push subscriptions on this device")
    sent = 0
    for sub in subs:
        ok = await _send_web_push(sub, {
            "title": "Creator Consultant",
            "body": "Test push notification — you're all set!",
            "url": "/site-visits",
        })
        if ok:
            sent += 1
    return {"ok": True, "sent": sent, "total": len(subs)}


# ---------------------- HOUSEKEEPING (daily) ----------------------

NOTIFICATION_TTL_DAYS = 30
_housekeeping_scheduler = None


async def _cleanup_old_read_notifications() -> int:
    """Daily job: drop in-app notifications that are older than 30 days AND have been read
    by at least one user. We keep brand-new unread items even if old so nothing slips through."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=NOTIFICATION_TTL_DAYS)).isoformat()
    res = await db.notifications.delete_many({
        "created_at": {"$lt": cutoff},
        "read_by.0": {"$exists": True},   # has at least one reader
    })
    if res.deleted_count:
        logger.info(f"Housekeeping: pruned {res.deleted_count} read notifications older than {NOTIFICATION_TTL_DAYS}d")
    return res.deleted_count


@api_router.post("/notifications/cleanup")
async def notifications_cleanup_now():
    """Manual trigger for the housekeeping job (admin convenience)."""
    user = get_current_user_safe() or {}
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin only")
    deleted = await _cleanup_old_read_notifications()
    return {"ok": True, "deleted": deleted}


async def _send_task_due_reminders() -> int:
    """Daily job: Send reminders for upcoming task due dates."""
    today = datetime.now(timezone.utc).date()
    sent_count = 0
    
    # Only look at incomplete tasks
    q = {"status": "pending"}
    
    async for task in db.tasks.find(q):
        reminders = []
        assigned_user = task.get("assigned_to_user_id")
        
        if task.get("category") == "structural":
            if task.get("site_visit_date") and task.get("site_visit_status", "todo") == "todo" and assigned_user:
                reminders.append((task["site_visit_date"], assigned_user, "Site Visit"))
            if task.get("preparation_date") and task.get("preparation_status", "todo") == "todo" and assigned_user:
                reminders.append((task["preparation_date"], assigned_user, "Preparation"))
            if task.get("submission_date") and task.get("submission_status", "todo") == "todo":
                reminders.append((task["submission_date"], "ACCOUNTANTS", "Submission"))
        else:
            if task.get("due_date") and assigned_user:
                reminders.append((task["due_date"], assigned_user, "Task Due"))
                
        for date_str, target, phase_name in reminders:
            try:
                due_date = datetime.fromisoformat(date_str.split("T")[0]).date()
            except Exception:
                continue
                
            start_date = None
            if task.get("start_date"):
                try:
                    start_date = datetime.fromisoformat(task["start_date"].split("T")[0]).date()
                except Exception:
                    pass
                    
            if start_date:
                timeline_days = (due_date - start_date).days
            else:
                timeline_days = 3
                
            days_until_due = (due_date - today).days
            
            should_send = False
            message = ""
            
            if days_until_due == 1:
                should_send = True
                message = f"Reminder: '{task.get('work', 'Untitled')}' {phase_name} is due tomorrow!"
            elif days_until_due == 0:
                should_send = True
                message = f"Reminder: '{task.get('work', 'Untitled')}' {phase_name} is due today!"
            elif days_until_due < 0:
                should_send = True
                overdue_days = abs(days_until_due)
                message = f"OVERDUE: '{task.get('work', 'Untitled')}' {phase_name} is overdue by {overdue_days} day{'s' if overdue_days != 1 else ''}!"
                    
            if should_send:
                targets = []
                if target == "ACCOUNTANTS":
                    accs = await db.users.find({"role": "account"}).to_list(None)
                    targets = [a["id"] for a in accs]
                else:
                    targets = [target]
                    
                for t_id in targets:
                    doc = {
                        "id": _new_id(),
                        "created_at": datetime.now(timezone.utc).isoformat(),
                        "title": f"{phase_name} Overdue!" if days_until_due < 0 else f"{phase_name} Reminder",
                        "message": message,
                        "target_user_id": t_id,
                        "target_role": None,
                        "related_entity_id": task["id"],
                        "read_by": []
                    }
                    await db.notifications.insert_one(doc)
                    await _push_to_user(t_id, {
                        "title": f"{phase_name} Overdue!" if days_until_due < 0 else f"{phase_name} Reminder",
                        "body": message,
                        "url": "/tasks"
                    })
                    sent_count += 1
            
    if sent_count > 0:
        logger.info(f"Housekeeping: sent {sent_count} task due reminders")
    return sent_count


@api_router.post("/notifications/trigger-task-reminders")
async def trigger_task_reminders_now():
    """Manual trigger for task reminders."""
    user = get_current_user_safe() or {}
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin only")
    sent = await _send_task_due_reminders()
    return {"ok": True, "sent": sent}


def _start_housekeeping_scheduler():
    """Run the cleanup once a day at 03:15 UTC."""
    global _housekeeping_scheduler
    if _housekeeping_scheduler is not None:
        return
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    sched = AsyncIOScheduler(timezone="UTC")
    sched.add_job(_cleanup_old_read_notifications, CronTrigger(hour=3, minute=15), id="cleanup_old_notifications", replace_existing=True)
    sched.add_job(_send_task_due_reminders, CronTrigger(hour=8, minute=0), id="task_due_reminders", replace_existing=True)
    sched.start()
    _housekeeping_scheduler = sched
    logger.info("Housekeeping scheduler started — daily cleanup at 03:15 UTC, reminders at 08:00 UTC")


def _stop_housekeeping_scheduler():
    global _housekeeping_scheduler
    if _housekeeping_scheduler is not None:
        _housekeeping_scheduler.shutdown(wait=False)
        _housekeeping_scheduler = None


@api_router.get("/site-visits/{vid}/pdf")
async def site_visit_pdf(vid: str):
    v = await db.site_visits.find_one({"id": vid}, {"_id": 0})
    if not v:
        raise HTTPException(404, "Site visit not found")
    await _enrich_site_visit(v)
    if v.get("project_id") and not v.get("project_visit_no"):
        v["project_visit_no"] = await _project_visit_no(v["project_id"], v["id"], v.get("created_at"))
    await _preload_visit_photo_bytes(v)
    return _render_site_visit_pdf_response(v)


# Public (no-auth) PDF endpoint — shared via WhatsApp link
@auth_public_router.get("/site-visits/public/{token}/pdf")
async def site_visit_public_pdf(token: str):
    v = await db.site_visits.find_one({"public_token": token}, {"_id": 0})
    if not v:
        raise HTTPException(404, "Site visit not found or link expired")
    await _enrich_site_visit(v)
    if v.get("project_id") and not v.get("project_visit_no"):
        v["project_visit_no"] = await _project_visit_no(v["project_id"], v["id"], v.get("created_at"))
    await _preload_visit_photo_bytes(v)
    return _render_site_visit_pdf_response(v)


async def _preload_visit_photo_bytes(v: dict) -> None:
    """Mutate v.photos[i] to add `_raw_bytes` for photos that only have a URL.
    This is needed because the PDF renderer is sync but photos now live in
    GridFS (async-only access)."""
    for p in (v.get("photos") or []):
        if p.get("data_url") or p.get("_raw_bytes"):
            continue
        if p.get("url"):
            try:
                p["_raw_bytes"] = await _load_photo_bytes(p["url"])
            except Exception:
                p["_raw_bytes"] = None


def _render_site_visit_pdf_response(v: dict) -> StreamingResponse:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    margin = 18 * mm
    # The Creator Consultant letterhead reserves the top ~5mm (clean white) and
    # the bottom ~32mm (green band + contact details). We keep our body well
    # inside those zones so nothing visually clashes.
    LH_TOP_RESERVE = 22 * mm   # space below top of page where our title sits
    LH_BOTTOM_RESERVE = 57 * mm  # space above the letterhead footer band (band is ~54mm tall)
    page_bottom_limit = LH_BOTTOM_RESERVE

    def header():
        # Slim title row — no full-width green band (the letterhead already
        # carries the brand). We just print the report title in dark green
        # and the visit code in accent green on the right.
        c.setFillColor(colors.HexColor("#0A2E1F"))
        c.setFont("Roboto-Bold", 14)
        c.drawString(margin, height - LH_TOP_RESERVE, "SITE VISIT REPORT")
        c.setFillColor(colors.HexColor("#10B981"))
        c.setFont("Roboto-Bold", 12)
        if v.get("project_visit_no"):
            c.drawRightString(width - margin, height - LH_TOP_RESERVE, f"VISIT NO. {int(v['project_visit_no'])}")
            c.setFillColor(colors.HexColor("#9CA3AF")); c.setFont("Roboto", 7.5)
            c.drawRightString(width - margin, height - LH_TOP_RESERVE - 2 * mm - 8, f"Ref {v.get('visit_code', '')}")
        else:
            c.drawRightString(width - margin, height - LH_TOP_RESERVE, v.get("visit_code", ""))
        # Thin underline
        c.setStrokeColor(colors.HexColor("#10B981"))
        c.setLineWidth(0.8)
        c.line(margin, height - LH_TOP_RESERVE - 2 * mm, width - margin, height - LH_TOP_RESERVE - 2 * mm)
        c.setFillColor(colors.black)
        c.setStrokeColor(colors.black)

    header()
    y = height - LH_TOP_RESERVE - 10 * mm
    c.setFont("Roboto", 8.5)
    meta_rows = [
        ("Job No", v.get("job_no") or "—", "Date", (v.get("visit_date") or "")[:10]),
        ("Customer", v.get("customer") or "—", "Site Location", v.get("site_location") or v.get("plot_no") or "—"),
        ("DRG No", v.get("drg_no") or "—", "Revision", v.get("revision") or "—"),
    ]
    # Add GPS row if captured
    if v.get("latitude") is not None and v.get("longitude") is not None:
        meta_rows.append((
            "GPS",
            f"{v.get('latitude'):.6f}, {v.get('longitude'):.6f}",
            "Accuracy",
            f"±{v.get('geo_accuracy'):.0f} m" if v.get('geo_accuracy') is not None else "—",
        ))
    for r in meta_rows:
        c.setFont("Roboto-Bold", 9); c.drawString(margin, y, r[0] + ":")
        c.setFont("Roboto", 8.5); c.drawString(margin + 22 * mm, y, str(r[1]))
        c.setFont("Roboto-Bold", 9); c.drawString(width / 2 + 5 * mm, y, r[2] + ":")
        c.setFont("Roboto", 8.5); c.drawString(width / 2 + 25 * mm, y, str(r[3]))
        y -= 6 * mm

    y -= 2 * mm
    c.setFillColor(colors.HexColor("#0A2E1F"))
    c.setFont("Roboto-Bold", 12)
    c.drawString(margin, y, f"Inspection of {v.get('inspection_title', '')}")
    c.setFillColor(colors.black); y -= 8 * mm

    styles = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=styles["Normal"], fontName="Roboto", fontSize=9, leading=12)
    data = [["Description", "Compliance", "Remark"]]
    for ci in (v.get("checklist") or []):
        comp = (ci.get("compliance") or "").upper()
        data.append([Paragraph(ci.get("label", ""), body), comp, Paragraph(ci.get("remark") or "—", body)])
    if len(data) > 1:
        tbl = Table(data, colWidths=[width - margin * 2 - 60 * mm, 28 * mm, 32 * mm])
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0A2E1F")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Roboto-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN", (1, 0), (1, -1), "CENTER"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        tw, th = tbl.wrapOn(c, width - margin * 2, height)
        tbl.drawOn(c, margin, y - th)
        y -= th + 6 * mm

    if v.get("observations"):
        if y < page_bottom_limit + 30 * mm:
            c.showPage(); header(); y = height - LH_TOP_RESERVE - 10 * mm
        c.setFont("Roboto-Bold", 12); c.setFillColor(colors.HexColor("#0A2E1F"))
        c.drawString(margin, y, "Observations:"); c.setFillColor(colors.black)
        y -= 6 * mm
        for i, obs in enumerate(v.get("observations") or [], 1):
            import re as _re
            from xml.sax.saxutils import escape as _xml_escape
            safe = _xml_escape(str(obs or ""))
            safe = _re.sub(r"(?i)\b(photos?\s*(?:no\.?\s*)?#?\s*\d+(?:\s*(?:,|&amp;|and|to|-)\s*\d+)*)",
                           lambda m: f'<font color="#0E9F6E"><b>{m.group(1)}</b></font>', safe)
            para = Paragraph(f"{i}. {safe}", body)
            w, h = para.wrap(width - margin * 2 - 6 * mm, 100 * mm)
            para.drawOn(c, margin + 4 * mm, y - h + 9)
            y -= h + 2 * mm
            if y < page_bottom_limit + 10 * mm:
                c.showPage(); header(); y = height - LH_TOP_RESERVE - 10 * mm

    if y < page_bottom_limit + 40 * mm:
        c.showPage(); header(); y = height - LH_TOP_RESERVE - 10 * mm
    y -= 8 * mm
    sig_w = 70 * mm; sig_h = 18 * mm
    for label, name_key, sig_key, x_off, phone_key in [
        ("Structural Engineer", "engineer_name", "engineer_signature", margin, None),
        ("Site Person", "site_person_name", "site_person_signature", margin + (width - margin * 2) / 2 + 5 * mm, "site_person_phone"),
    ]:
        c.setFont("Roboto-Bold", 9); c.setFillColor(colors.black)
        c.drawString(x_off, y, label + ":")
        sig_io = _base64_image_from_data_url(v.get(sig_key, ""))
        if sig_io:
            try:
                c.drawImage(ImageReader(sig_io), x_off, y - sig_h - 2 * mm, width=sig_w, height=sig_h, preserveAspectRatio=True, mask='auto')
            except Exception:
                pass
        c.setFont("Roboto", 8.5)
        c.drawString(x_off, y - sig_h - 6 * mm, f"Name: {v.get(name_key) or '—'}")
        if phone_key and v.get(phone_key):
            c.drawString(x_off, y - sig_h - 10 * mm, f"Phone: {v.get(phone_key)}")
    y -= sig_h + 12 * mm

    photos = v.get("photos") or []
    if photos:
        readers = []
        for p in photos:
            img_reader = _photo_to_image_reader(p)
            if not img_reader and p.get("_raw_bytes"):
                try:
                    img_reader = ImageReader(io.BytesIO(p["_raw_bytes"]))
                except Exception:
                    img_reader = None
            if img_reader:
                readers.append((img_reader, (p.get("caption") or "").strip()))
        gap = 5 * mm
        cap_h = 5 * mm
        cell_w = (width - margin * 2 - gap) / 2
        for start in range(0, len(readers), 4):
            page_items = readers[start:start + 4]
            c.showPage(); header(); y = height - LH_TOP_RESERVE - 10 * mm
            c.setFont("Roboto-Bold", 12); c.setFillColor(colors.HexColor("#0A2E1F"))
            c.drawString(margin, y, "Site Visit Images & Remarks:"); c.setFillColor(colors.black)
            y -= 6 * mm
            top = y
            bottom = page_bottom_limit + 4 * mm
            rows = 2 if len(page_items) > 2 else 1
            cell_h = (top - bottom - gap * (rows - 1)) / rows
            img_h = cell_h - cap_h
            for i, (img_reader, cap) in enumerate(page_items):
                col, row = i % 2, i // 2
                if len(page_items) == 1:
                    x = margin; w_cell = width - margin * 2
                else:
                    x = margin + col * (cell_w + gap); w_cell = cell_w
                cell_top = top - row * (cell_h + gap)
                draw_reader = img_reader
                try:
                    pil = getattr(img_reader, "_image", None)
                    if pil is not None:
                        iw, ih = pil.size
                        target = w_cell / img_h
                        src = iw / ih
                        # cover-crop only when we'd trim <= 45% of a side; otherwise keep whole photo centered
                        if src > target:
                            new_w = int(ih * target); frac = 1 - new_w / iw
                            if frac <= 0.45:
                                off = (iw - new_w) // 2
                                draw_reader = ImageReader(pil.crop((off, 0, off + new_w, ih)))
                        elif src < target:
                            new_h = int(iw / target); frac = 1 - new_h / ih
                            if frac <= 0.45:
                                off = (ih - new_h) // 2
                                draw_reader = ImageReader(pil.crop((0, off, iw, off + new_h)))
                except Exception:
                    draw_reader = img_reader
                try:
                    c.drawImage(draw_reader, x, cell_top - img_h, width=w_cell, height=img_h,
                                preserveAspectRatio=True, anchor='c', mask='auto')
                except Exception:
                    pass
                label = f"Photo {start + i + 1}"
                c.setFont("Roboto-Bold", 8.5)
                lw = c.stringWidth(label, "Roboto-Bold", 8.5)
                cap_txt = f" — {cap[:80]}" if cap else ""
                cw = c.stringWidth(cap_txt, "Roboto", 8.5) if cap_txt else 0
                sx = x + (w_cell - lw - cw) / 2
                ly = cell_top - img_h - 3.5 * mm
                c.setFillColor(colors.HexColor("#0A2E1F")); c.drawString(sx, ly, label)
                if cap_txt:
                    c.setFont("Roboto", 8.5); c.setFillColor(colors.black); c.drawString(sx + lw, ly, cap_txt)
                c.setFillColor(colors.black)

    c.showPage(); c.save()
    pdf_bytes = buf.getvalue(); buf.close()
    # Stamp the Creator Consultant letterhead under every page
    pdf_bytes = _apply_letterhead(pdf_bytes)
    import re as _re
    parts = [str(v.get("job_no") or v.get("project_code") or v.get("visit_code") or "site_visit").strip()]
    plot = str(v.get("plot_no") or "").strip()
    if plot:
        parts.append(plot if plot.lower().startswith("plot") else f"Plot {plot}")
    if v.get("project_visit_no"):
        parts.append(f"Visit {int(v['project_visit_no'])}")
    vd = str(v.get("visit_date") or "")[:10]
    try:
        parts.append(datetime.strptime(vd, "%Y-%m-%d").strftime("%d-%m-%Y"))
    except ValueError:
        if vd:
            parts.append(vd)
    fname = _re.sub(r'[\\/:*?"<>|]+', "-", " - ".join(parts)) + ".pdf"
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ---------------------- TASKS ----------------------

class TaskIn(BaseModel):
    category: str                        # "engineering", "accounting", or "structural"
    project_id: Optional[str] = None     # Reference to project for engineering/accounting
    audit_id: Optional[str] = None       # Reference to audit for accounting/structural
    audit_offer_no: Optional[str] = ""   # Pre-filled from audit for structural
    site_location: Optional[str] = ""    # Pre-filled from project, editable
    work: Optional[str] = ""             # Optional short work summary
    description: Optional[str] = ""      # extra notes / description (kept for backward compatibility with engineering/structural)
    notes: Optional[str] = ""            # New field for accounting
    contact_name: Optional[str] = ""
    contact_no: Optional[str] = ""
    start_date: Optional[str] = None
    due_date: Optional[str] = None       # kept for engineering
    follow_up_date: Optional[str] = None # new field for accounting
    site_visit_date: Optional[str] = None
    site_visit_status: str = "todo"
    submission_date: Optional[str] = None
    submission_status: str = "todo"
    preparation_date: Optional[str] = None
    preparation_status: str = "todo"
    assigned_to_user_id: Optional[str] = None
    assigned_to_accountant_id: Optional[str] = None


class TaskOut(BaseModel):
    id: str
    sr_no: int
    category: str
    project_id: Optional[str] = None
    project_code: str = ""
    project_name: str = ""
    job_no: str = ""
    audit_id: Optional[str] = None
    audit_code: str = ""
    audit_offer_no: str = ""
    site_location: Optional[str] = ""
    work: str = ""
    description: str = ""
    notes: str = ""
    contact_name: str = ""
    contact_no: str = ""
    start_date: Optional[str] = None
    due_date: Optional[str] = None
    follow_up_date: Optional[str] = None
    site_visit_date: Optional[str] = None
    site_visit_status: str = "todo"
    site_visit_completed_at: Optional[str] = None
    submission_date: Optional[str] = None
    submission_status: str = "todo"
    submission_completed_at: Optional[str] = None
    preparation_date: Optional[str] = None
    preparation_status: str = "todo"
    preparation_completed_at: Optional[str] = None
    status: str = "pending"
    completed_at: Optional[str] = None
    assigned_to_user_id: Optional[str] = None
    assigned_to_name: str = ""
    assigned_to_username: str = ""
    assigned_to_color: str = ""
    assigned_to_accountant_id: Optional[str] = None
    assigned_accountant_name: str = ""
    assigned_accountant_username: str = ""
    assigned_accountant_color: str = ""
    created_by_user_id: Optional[str] = None
    created_by_username: str = ""
    created_at: str
    invoice_id: Optional[str] = None
    invoice_no: Optional[str] = ""
    hold_reason: Optional[str] = None
    invoice_payable: Optional[float] = None
    invoice_received: Optional[float] = None
    invoice_balance: Optional[float] = None


class PaginatedTasks(BaseModel):
    data: List[TaskOut]
    total: int
    total_all: int = 0
    total_pending: int = 0
    total_in_progress: int = 0
    total_hold: int = 0
    total_done: int = 0
    total_cancelled: int = 0
    total_overdue: int = 0

async def _enrich_task(t: dict):
    if t.get("assigned_to_user_id"):
        u = await db.users.find_one({"id": t["assigned_to_user_id"]}, {"_id": 0, "name": 1, "username": 1, "color": 1})
        if u:
            t["assigned_to_name"] = u.get("name") or ""
            t["assigned_to_username"] = u.get("username") or ""
            t["assigned_to_color"] = u.get("color") or ""

    if t.get("assigned_to_accountant_id"):
        u = await db.users.find_one({"id": t["assigned_to_accountant_id"]}, {"_id": 0, "name": 1, "username": 1, "color": 1})
        if u:
            t["assigned_accountant_name"] = u.get("name") or ""
            t["assigned_accountant_username"] = u.get("username") or ""
            t["assigned_accountant_color"] = u.get("color") or ""

    if t.get("invoice_id"):
        inv = await db.invoices.find_one({"id": t["invoice_id"]}, {"_id": 0})
        if inv:
            amts = _compute_invoice_amounts(inv)
            t["invoice_payable"] = amts["payable"]
            t["invoice_received"] = amts["received"]
            t["invoice_balance"] = amts["balance"]
            
    # Enrich project details
    if t.get("project_id"):
        p = await db.projects.find_one({"id": t["project_id"]}, {"_id": 0, "project_code": 1, "job_no": 1, "name": 1})
        if p:
            t["project_name"] = p.get("name") or ""
            t["job_no"] = p.get("job_no") or ""
            if not t.get("project_code"):
                t["project_code"] = p.get("job_no") or p.get("project_code") or ""
    elif t.get("audit_id"):
        a = await db.audits.find_one({"id": t["audit_id"]}, {"_id": 0, "audit_code": 1, "audit_offer": 1})
        if a:
            t["project_name"] = a.get("audit_offer") or "Structural Audit"
            if not t.get("audit_code"):
                t["audit_code"] = a.get("audit_code") or ""
            if not t.get("audit_offer_no"):
                t["audit_offer_no"] = a.get("audit_offer") or ""


async def _get_task_role_query(user: dict) -> dict:
    if not user or user.get("role") == "admin":
        return {}
    role = (user.get("role") or "").lower()
    user_id = user.get("id")

    if role in ("engineer", "draftsman"):
        colleagues = await db.users.find({"role": {"$in": ["engineer", "draftsman", "admin"]}}, {"_id": 0, "id": 1}).to_list(None)
        colleague_ids = [u["id"] for u in colleagues if "id" in u]
        return {
            "$or": [
                {"assigned_to_user_id": {"$in": colleague_ids}},
                {"assigned_to_user_id": user_id},
                {"assigned_to_accountant_id": user_id},
                {"created_by_user_id": user_id},
                {"category": {"$in": ["engineering", "structural"]}}
            ]
        }
    elif role in ("account", "accountant"):
        colleagues = await db.users.find({"role": {"$in": ["account", "accountant", "admin"]}}, {"_id": 0, "id": 1}).to_list(None)
        colleague_ids = [u["id"] for u in colleagues if "id" in u]
        return {
            "$or": [
                {"assigned_to_accountant_id": {"$in": colleague_ids}},
                {"assigned_to_user_id": {"$in": colleague_ids}},
                {"assigned_to_user_id": user_id},
                {"assigned_to_accountant_id": user_id},
                {"created_by_user_id": user_id},
                {"category": {"$in": ["accounting", "structural"]}}
            ]
        }
    else:
        return {
            "$or": [
                {"assigned_to_user_id": user_id},
                {"assigned_to_accountant_id": user_id},
                {"created_by_user_id": user_id}
            ]
        }


def _can_modify_task(task: dict, user: dict) -> bool:
    if not user:
        return False
    return True


@api_router.get("/tasks")
async def list_tasks(category: Optional[str] = None, project_id: Optional[str] = None):
    user = get_current_user_safe()
    query: dict = {}
    role_q = await _get_task_role_query(user)
    if role_q:
        query.update(role_q)
        
    if category:
        query["category"] = category
    if project_id:
        query["project_id"] = project_id
    items = await db.tasks.find(query, {"_id": 0}).sort("created_at", -1).to_list(2000)
    for idx, t in enumerate(items):
        t["sr_no"] = idx + 1
        await _enrich_task(t)
    return items


@api_router.get("/tasks/filter-options")
async def get_task_filter_options(category: Optional[str] = None):
    user = get_current_user_safe()
    base_query: dict = {}
    role_q = await _get_task_role_query(user)
    if role_q:
        base_query["$and"] = base_query.get("$and", [])
        base_query["$and"].append(role_q)
    if category:
        base_query["category"] = category
        
    tasks = await db.tasks.find(base_query, {
        "_id": 0,
        "project_id": 1,
        "audit_id": 1,
        "project_name": 1,
        "job_no": 1,
        "project_code": 1,
        "audit_code": 1,
        "audit_offer_no": 1,
        "assigned_to_user_id": 1,
        "assigned_to_accountant_id": 1,
        "assigned_to_username": 1,
        "created_by_user_id": 1,
        "created_by_username": 1,
        "status": 1
    }).to_list(5000)
    
    user_ids = set()
    for t in tasks:
        if t.get("assigned_to_user_id"):
            user_ids.add(t["assigned_to_user_id"])
        if t.get("assigned_to_accountant_id"):
            user_ids.add(t["assigned_to_accountant_id"])
        if t.get("created_by_user_id"):
            user_ids.add(t["created_by_user_id"])
            
    users_cursor = await db.users.find({"id": {"$in": list(user_ids)}}, {"_id": 0, "id": 1, "username": 1, "name": 1}).to_list(None)
    user_map = {}
    for u in users_cursor:
        display = u.get("name") or u.get("username")
        user_map[u["id"]] = {"id": u["id"], "username": u.get("username"), "name": display}

    project_numbers = set()
    assigned_to_map = {}
    assigned_by_map = {}
    statuses = set()

    for t in tasks:
        if t.get("project_name"):
            project_numbers.add(t["project_name"].strip())
        if t.get("job_no"):
            project_numbers.add(t["job_no"].strip())
        if t.get("project_code"):
            project_numbers.add(t["project_code"].strip())
        if t.get("audit_code"):
            project_numbers.add(t["audit_code"].strip())
        if t.get("audit_offer_no"):
            project_numbers.add(t["audit_offer_no"].strip())
            
        # Assigned to
        uid = t.get("assigned_to_user_id") or t.get("assigned_to_accountant_id")
        if uid and uid in user_map:
            u_info = user_map[uid]
            key = u_info["username"] or u_info["id"]
            assigned_to_map[key] = u_info["name"] or u_info["username"]
        elif t.get("assigned_to_username"):
            un = t["assigned_to_username"].strip()
            assigned_to_map[un] = un
            
        # Assigned by
        c_uid = t.get("created_by_user_id")
        if c_uid and c_uid in user_map:
            u_info = user_map[c_uid]
            key = u_info["username"] or u_info["id"]
            assigned_by_map[key] = u_info["name"] or u_info["username"]
        elif t.get("created_by_username"):
            un = t["created_by_username"].strip()
            assigned_by_map[un] = un

        if t.get("status"):
            statuses.add(t["status"].strip().lower())

    return {
        "project_numbers": sorted([p for p in project_numbers if p]),
        "assigned_to": [{"value": k, "label": v} for k, v in sorted(assigned_to_map.items(), key=lambda x: x[1].lower())],
        "assigned_by": [{"value": k, "label": v} for k, v in sorted(assigned_by_map.items(), key=lambda x: x[1].lower())],
        "statuses": sorted([s for s in statuses if s])
    }


@api_router.get("/tasks/paginated", response_model=PaginatedTasks)
async def list_tasks_paginated(
    page: int = 1, 
    limit: int = 25, 
    q: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    project_code: Optional[str] = None,
    assigned_to: Optional[str] = None,
    assigned_by: Optional[str] = None,
    due_from: Optional[str] = None,
    due_to: Optional[str] = None,
    overdue: Optional[bool] = None,
    sort_by: Optional[str] = "created_at",
    sort_dir: Optional[str] = "desc"
):
    skip = (page - 1) * limit
    user = get_current_user_safe()
    base_query: dict = {}
    role_q = await _get_task_role_query(user)
    if role_q:
        base_query["$and"] = base_query.get("$and", [])
        base_query["$and"].append(role_q)
        
    if category:
        base_query["category"] = category
        
    if q:
        s = q.strip()
        search_or = [
            {"work": {"$regex": s, "$options": "i"}},
            {"description": {"$regex": s, "$options": "i"}},
            {"project_code": {"$regex": s, "$options": "i"}},
            {"audit_code": {"$regex": s, "$options": "i"}},
            {"site_location": {"$regex": s, "$options": "i"}},
            {"project_name": {"$regex": s, "$options": "i"}},
            {"assigned_to_username": {"$regex": s, "$options": "i"}},
            {"client_name": {"$regex": s, "$options": "i"}}
        ]
        base_query["$and"] = base_query.get("$and", [])
        base_query["$and"].append({"$or": search_or})

    if project_code:
        matching_proj_ids = [p["id"] async for p in db.projects.find({
            "$or": [
                {"name": project_code}, 
                {"job_no": project_code}, 
                {"project_code": project_code}
            ]
        }, {"_id": 0, "id": 1})]
        matching_audit_ids = [a["id"] async for a in db.audits.find({
            "$or": [
                {"audit_offer": project_code}, 
                {"audit_code": project_code}
            ]
        }, {"_id": 0, "id": 1})]
        
        proj_filter_or = [
            {"project_code": project_code},
            {"audit_code": project_code},
            {"audit_offer_no": project_code},
            {"project_name": project_code},
            {"job_no": project_code}
        ]
        if matching_proj_ids:
            proj_filter_or.append({"project_id": {"$in": matching_proj_ids}})
        if matching_audit_ids:
            proj_filter_or.append({"audit_id": {"$in": matching_audit_ids}})

        base_query["$and"] = base_query.get("$and", [])
        base_query["$and"].append({"$or": proj_filter_or})

    if assigned_to:
        matched_users = await db.users.find({
            "$or": [
                {"id": assigned_to},
                {"username": assigned_to},
                {"name": assigned_to}
            ]
        }, {"_id": 0, "id": 1, "username": 1}).to_list(None)
        matched_ids = [u["id"] for u in matched_users if "id" in u]
        matched_usernames = [u["username"] for u in matched_users if "username" in u]
        if assigned_to not in matched_ids:
            matched_ids.append(assigned_to)
        if assigned_to not in matched_usernames:
            matched_usernames.append(assigned_to)

        base_query["$and"] = base_query.get("$and", [])
        base_query["$and"].append({
            "$or": [
                {"assigned_to_user_id": {"$in": matched_ids}},
                {"assigned_to_accountant_id": {"$in": matched_ids}},
                {"assigned_to_username": {"$in": matched_usernames}}
            ]
        })

    if assigned_by:
        matched_users = await db.users.find({
            "$or": [
                {"id": assigned_by},
                {"username": assigned_by},
                {"name": assigned_by}
            ]
        }, {"_id": 0, "id": 1, "username": 1}).to_list(None)
        matched_ids = [u["id"] for u in matched_users if "id" in u]
        matched_usernames = [u["username"] for u in matched_users if "username" in u]
        if assigned_by not in matched_ids:
            matched_ids.append(assigned_by)
        if assigned_by not in matched_usernames:
            matched_usernames.append(assigned_by)

        base_query["$and"] = base_query.get("$and", [])
        base_query["$and"].append({
            "$or": [
                {"created_by_user_id": {"$in": matched_ids}},
                {"created_by_username": {"$in": matched_usernames}}
            ]
        })
        
    total_all = await db.tasks.count_documents(base_query)

    # Due-date range filter (due_date stored as YYYY-MM-DD or ISO datetime string)
    if due_from or due_to:
        date_q: dict = {}
        if due_from:
            date_q["$gte"] = due_from[:10]
        if due_to:
            try:
                end_dt = datetime.strptime(due_to[:10], "%Y-%m-%d") + timedelta(days=1)
                date_q["$lt"] = end_dt.strftime("%Y-%m-%d")
            except Exception:
                date_q["$lte"] = due_to[:10] + "T23:59:59"
        base_query["$and"] = base_query.get("$and", [])
        base_query["$and"].append({"due_date": date_q})

    # Overdue filter: due_date before today AND not done/cancelled
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    overdue_query = copy.deepcopy(base_query)
    overdue_query["$and"] = overdue_query.get("$and", [])
    overdue_query["$and"].append({
        "due_date": {"$nin": [None, ""], "$lt": today_str},
        "status": {"$nin": ["done", "cancelled"]},
    })
    total_overdue = await db.tasks.count_documents(overdue_query)
    if overdue:
        base_query = overdue_query

    pending_query = base_query.copy()
    pending_query["status"] = {"$in": ["pending", None, ""]}
    total_pending = await db.tasks.count_documents(pending_query)

    in_progress_query = base_query.copy()
    in_progress_query["status"] = {"$in": ["in progress", "follow up required"]}
    total_in_progress = await db.tasks.count_documents(in_progress_query)

    hold_query = base_query.copy()
    hold_query["status"] = "hold"
    total_hold = await db.tasks.count_documents(hold_query)
    
    done_query = base_query.copy()
    done_query["status"] = "done"
    total_done = await db.tasks.count_documents(done_query)

    cancelled_query = base_query.copy()
    cancelled_query["status"] = "cancelled"
    total_cancelled = await db.tasks.count_documents(cancelled_query)

    query = base_query.copy()
    if status:
        status_list = [s.strip() for s in status.split(",")]
        match_in = []
        for s in status_list:
            if s == "pending":
                match_in.extend(["pending", None, ""])
            else:
                match_in.append(s)
        query["status"] = {"$in": match_in}
            
    total = await db.tasks.count_documents(query)

    sort_order = -1 if sort_dir == "desc" else 1
    sort_field = sort_by if sort_by else "created_at"

    pipeline = [
        {"$match": query},
        {"$addFields": {
            "computed_sort_code": {
                "$cond": [
                    { "$gt": [{ "$strLenCP": { "$ifNull": ["$audit_code", ""] } }, 0] },
                    "$audit_code",
                    "$project_code"
                ]
            }
        }},
        {"$sort": {
            ("computed_sort_code" if sort_field == "project_code" else sort_field): sort_order
        }},
        {"$skip": skip},
        {"$limit": limit},
        {"$project": {"_id": 0, "computed_sort_code": 0}}
    ]

    items = await db.tasks.aggregate(pipeline, collation={"locale": "en", "strength": 2}).to_list(limit)
    
    # Needs to match sr_no for current page
    for idx, t in enumerate(items):
        t["sr_no"] = skip + idx + 1
        await _enrich_task(t)
        
    return {"data": items, "total": total, "total_all": total_all, "total_pending": total_pending, "total_in_progress": total_in_progress, "total_hold": total_hold, "total_done": total_done, "total_cancelled": total_cancelled, "total_overdue": total_overdue}

@api_router.post("/tasks")
async def create_task(data: TaskIn):
    user = get_current_user_safe()
    if data.category not in ("engineering", "accounting", "structural"):
        raise HTTPException(400, "category must be 'engineering', 'accounting', or 'structural'")
    if data.assigned_to_user_id:
        if not await db.users.find_one({"id": data.assigned_to_user_id}):
            raise HTTPException(404, "Assigned user not found")
    if data.assigned_to_accountant_id:
        if not await db.users.find_one({"id": data.assigned_to_accountant_id}):
            raise HTTPException(404, "Assigned accountant not found")

    doc = data.model_dump()
    doc["id"] = _new_id()
    doc["status"] = "in progress" if data.category == "engineering" else "pending"
    doc["project_code"] = ""
    doc["audit_code"] = ""
    doc["created_by_user_id"] = user["id"] if user else None
    doc["created_by_username"] = user.get("username", "") if user else ""
    doc["created_at"] = _now()

    if data.project_id:
        p = await db.projects.find_one({"id": data.project_id}, {"_id": 0, "site_location": 1, "project_code": 1, "job_no": 1, "name": 1})
        if p:
            doc["project_name"] = p.get("name") or ""
            doc["job_no"] = p.get("job_no") or ""
            doc["project_code"] = p.get("job_no") or p.get("project_code") or ""
            if not (data.site_location or "").strip():
                doc["site_location"] = p.get("site_location") or ""
    elif data.audit_id:
        a = await db.audits.find_one({"id": data.audit_id}, {"_id": 0, "address": 1, "audit_code": 1, "audit_offer": 1})
        if a:
            doc["project_name"] = a.get("audit_offer") or "Structural Audit"
            doc["audit_code"] = a.get("audit_code") or ""
            doc["audit_offer_no"] = a.get("audit_offer") or ""
            if not (data.site_location or "").strip():
                doc["site_location"] = a.get("address") or ""

    await db.tasks.insert_one(doc.copy())
    doc["sr_no"] = 1
    await _enrich_task(doc)
    doc.pop("_id", None)
    
    if doc.get("assigned_to_user_id"):
        message = f"You have been assigned a task: {doc.get('work')}"
        if doc.get("submission_date"):
            message += f" (Due: {doc['submission_date']})"
        await _notify_user(
            user_id=doc["assigned_to_user_id"],
            message=message,
            related_task_id=doc["id"]
        )
        
    if doc.get("assigned_to_accountant_id"):
        message = f"You have been assigned a task: {doc.get('work')}"
        if doc.get("submission_date"):
            message += f" (Due: {doc['submission_date']})"
        await _notify_user(
            user_id=doc["assigned_to_accountant_id"],
            message=message,
            related_task_id=doc["id"]
        )
        
    return doc


class BulkTasksIn(BaseModel):
    tasks: List[TaskIn]


@api_router.post("/tasks/bulk")
async def create_tasks_bulk(data: BulkTasksIn):
    if not data.tasks:
        raise HTTPException(400, "No tasks provided")
    if len(data.tasks) > 100:
        raise HTTPException(400, "Max 100 tasks per batch")
    created, errors = [], []
    for i, t in enumerate(data.tasks):
        try:
            created.append(await create_task(t))
        except HTTPException as e:
            errors.append({"index": i, "detail": e.detail})
    return {"created": len(created), "tasks": created, "errors": errors}


@api_router.put("/tasks/{task_id}")
async def update_task(task_id: str, data: TaskIn):
    old_task = await db.tasks.find_one({"id": task_id})
    if not old_task:
        raise HTTPException(404, "Task not found")
    user = get_current_user_safe()
    if not _can_modify_task(old_task, user):
        raise HTTPException(403, "You can only view tasks assigned to other team members.")
    if data.assigned_to_user_id:
        if not await db.users.find_one({"id": data.assigned_to_user_id}):
            raise HTTPException(404, "Assigned user not found")
    if data.assigned_to_accountant_id:
        if not await db.users.find_one({"id": data.assigned_to_accountant_id}):
            raise HTTPException(404, "Assigned accountant not found")

    update = data.model_dump()
    if data.project_id:
        p = await db.projects.find_one({"id": data.project_id}, {"_id": 0, "site_location": 1, "project_code": 1, "job_no": 1, "name": 1})
        if p:
            update["project_name"] = p.get("name") or ""
            update["job_no"] = p.get("job_no") or ""
            update["project_code"] = p.get("job_no") or p.get("project_code") or ""
            if not (data.site_location or "").strip():
                update["site_location"] = p.get("site_location") or ""
    elif data.audit_id:
        a = await db.audits.find_one({"id": data.audit_id}, {"_id": 0, "address": 1, "audit_code": 1, "audit_offer": 1})
        if a:
            update["project_name"] = a.get("audit_offer") or "Structural Audit"
            update["audit_code"] = a.get("audit_code") or ""
            update["audit_offer_no"] = a.get("audit_offer") or ""
            if not (data.site_location or "").strip():
                update["site_location"] = a.get("address") or ""

    result = await db.tasks.find_one_and_update(
        {"id": task_id}, {"$set": update}, return_document=True, projection={"_id": 0}
    )
    
    assigned_changed = result.get("assigned_to_user_id") and result.get("assigned_to_user_id") != old_task.get("assigned_to_user_id")
    due_date_changed = result.get("submission_date") and result.get("submission_date") != old_task.get("submission_date")
    
    if result.get("assigned_to_user_id") and (assigned_changed or due_date_changed):
        message = f"You have been assigned a task: {result.get('work')}" if assigned_changed else f"Deadline updated for task: {result.get('work')}"
        if result.get("submission_date"):
            message += f" (Due: {result['submission_date']})"
        await _notify_user(
            user_id=result["assigned_to_user_id"],
            message=message,
            related_task_id=result["id"]
        )

    accountant_changed = result.get("assigned_to_accountant_id") and result.get("assigned_to_accountant_id") != old_task.get("assigned_to_accountant_id")
    if result.get("assigned_to_accountant_id") and (accountant_changed or due_date_changed):
        message = f"You have been assigned a task: {result.get('work')}" if accountant_changed else f"Deadline updated for task: {result.get('work')}"
        if result.get("submission_date"):
            message += f" (Due: {result['submission_date']})"
        await _notify_user(
            user_id=result["assigned_to_accountant_id"],
            message=message,
            related_task_id=result["id"]
        )

    result["sr_no"] = 0
    await _enrich_task(result)
    return result


@api_router.delete("/tasks/{task_id}")
async def delete_task(task_id: str, user: dict = Depends(get_current_user_safe)):
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    result = await db.tasks.delete_one({"id": task_id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Task not found")
    return {"ok": True}


class TaskBulkDelete(BaseModel):
    ids: List[str]


@api_router.post("/tasks/bulk-delete")
async def bulk_delete_tasks(data: TaskBulkDelete):
    _require_admin()
    ids = [i for i in dict.fromkeys(data.ids or []) if i]
    if not ids:
        raise HTTPException(400, "No tasks selected")
    if len(ids) > 500:
        raise HTTPException(400, "Too many tasks selected at once (max 500)")
    result = await db.tasks.delete_many({"id": {"$in": ids}})
    return {"ok": True, "deleted": result.deleted_count}


class TaskBulkStatus(BaseModel):
    ids: List[str]
    status: str
    hold_reason: Optional[str] = None


@api_router.post("/tasks/bulk-status")
async def bulk_update_task_status(data: TaskBulkStatus):
    _require_admin()
    if data.status not in ["in progress", "hold", "done", "cancelled"]:
        raise HTTPException(400, "Invalid status")
    ids = [i for i in dict.fromkeys(data.ids or []) if i]
    if not ids:
        raise HTTPException(400, "No tasks selected")
    fields = {"status": data.status}
    if data.status == "hold":
        reason = (data.hold_reason or "").strip()
        if not reason:
            raise HTTPException(400, "A reason is required to put tasks on hold")
        fields["hold_reason"] = reason[:200]
    else:
        fields["hold_reason"] = None
    if data.status == "done":
        fields["completed_at"] = _now()
    else:
        fields["completed_at"] = None
    result = await db.tasks.update_many({"id": {"$in": ids}}, {"$set": fields})
    return {"ok": True, "updated": result.modified_count}


class TaskBulkAssign(BaseModel):
    ids: List[str]
    assigned_to_user_id: str


@api_router.post("/tasks/bulk-assign")
async def bulk_assign_tasks(data: TaskBulkAssign):
    _require_admin()
    ids = [i for i in dict.fromkeys(data.ids or []) if i]
    if not ids:
        raise HTTPException(400, "No tasks selected")
    target = await db.users.find_one({"id": data.assigned_to_user_id}, {"_id": 0, "id": 1, "username": 1})
    if not target:
        raise HTTPException(400, "Selected user not found")
    tasks = await db.tasks.find({"id": {"$in": ids}}, {"_id": 0, "id": 1, "work": 1, "submission_date": 1, "assigned_to_user_id": 1}).to_list(length=None)
    result = await db.tasks.update_many({"id": {"$in": ids}}, {"$set": {"assigned_to_user_id": target["id"]}})
    moved = [t for t in tasks if t.get("assigned_to_user_id") != target["id"]]
    if moved:
        message = f"{len(moved)} task{'s' if len(moved) != 1 else ''} reassigned to you: " + "; ".join((t.get("work") or "")[:40] for t in moved[:3])
        if len(moved) > 3:
            message += f" (+{len(moved) - 3} more)"
        await _notify_user(user_id=target["id"], message=message, related_task_id=moved[0]["id"])
    return {"ok": True, "updated": result.modified_count}


class TaskBulkDueDate(BaseModel):
    ids: List[str]
    mode: str = "set"  # set | shift
    date: Optional[str] = None  # YYYY-MM-DD for set
    days: Optional[int] = None  # +/- days for shift


@api_router.post("/tasks/bulk-due-date")
async def bulk_update_due_date(data: TaskBulkDueDate):
    _require_admin()
    ids = [i for i in dict.fromkeys(data.ids or []) if i]
    if not ids:
        raise HTTPException(400, "No tasks selected")
    if data.mode == "set":
        try:
            new_date = datetime.strptime((data.date or "")[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
        except ValueError:
            raise HTTPException(400, "Pick a valid date")
        r1 = await db.tasks.update_many({"id": {"$in": ids}, "category": "accounting"}, {"$set": {"follow_up_date": new_date}})
        r2 = await db.tasks.update_many({"id": {"$in": ids}, "category": {"$ne": "accounting"}}, {"$set": {"due_date": new_date}})
        return {"ok": True, "updated": r1.modified_count + r2.modified_count, "skipped": 0}
    if data.mode == "shift":
        if not data.days:
            raise HTTPException(400, "Enter the number of days to shift (e.g. 7 or -3)")
        if abs(data.days) > 3650:
            raise HTTPException(400, "Shift is too large")
        tasks = await db.tasks.find({"id": {"$in": ids}}, {"_id": 0, "id": 1, "category": 1, "due_date": 1, "follow_up_date": 1}).to_list(length=None)
        updated = skipped = 0
        for t in tasks:
            field = "follow_up_date" if t.get("category") == "accounting" else "due_date"
            raw = (t.get(field) or "")[:10]
            try:
                d = datetime.strptime(raw, "%Y-%m-%d")
            except ValueError:
                skipped += 1
                continue
            await db.tasks.update_one({"id": t["id"]}, {"$set": {field: (d + timedelta(days=data.days)).strftime("%Y-%m-%d")}})
            updated += 1
        return {"ok": True, "updated": updated, "skipped": skipped}
    raise HTTPException(400, "Invalid mode")


class TaskStatusUpdate(BaseModel):
    status: str
    hold_reason: Optional[str] = None

@api_router.put("/tasks/{task_id}/status")
async def update_task_status(task_id: str, data: TaskStatusUpdate):
    if data.status not in ["pending", "in progress", "hold", "follow up required", "done", "cancelled"]:
        raise HTTPException(400, "Invalid status")
    
    t = await db.tasks.find_one({"id": task_id})
    if not t:
        raise HTTPException(404, "Task not found")
    user = get_current_user_safe()
    if not _can_modify_task(t, user):
        raise HTTPException(403, "You can only view tasks assigned to other team members.")
    
    update_fields = {"status": data.status}
    if data.status == "hold":
        reason = (data.hold_reason or "").strip()
        if not reason:
            raise HTTPException(400, "A reason is required to put a task on hold")
        update_fields["hold_reason"] = reason[:200]
    else:
        update_fields["hold_reason"] = None
    if data.status == "done" and t.get("status") != "done":
        update_fields["completed_at"] = _now()
    elif data.status != "done" and t.get("completed_at"):
        update_fields["completed_at"] = None

    result = await db.tasks.find_one_and_update(
        {"id": task_id},
        {"$set": update_fields},
        return_document=True,
        projection={"_id": 0}
    )
    
    if data.status == "done" and t.get("status") != "done":
        pass # Accountant notification moved to phase completion
    result["sr_no"] = 0
    await _enrich_task(result)
    return result

class TaskPhaseUpdate(BaseModel):
    phase: str
    status: str

@api_router.put("/tasks/{task_id}/phase")
async def update_task_phase(task_id: str, data: TaskPhaseUpdate):
    user = get_current_user_safe()
    if not user:
        raise HTTPException(401, "Not authenticated")
    role = user.get("role")
    
    t = await db.tasks.find_one({"id": task_id})
    if not t:
        raise HTTPException(404, "Task not found")
        
    if data.phase in ["site_visit", "preparation"]:
        if role not in ["admin", "engineer"]:
            raise HTTPException(403, f"Only engineers can update {data.phase}")
        if role != "admin" and t.get("assigned_to_user_id") and t.get("assigned_to_user_id") != user.get("id") and t.get("created_by_user_id") != user.get("id"):
            raise HTTPException(403, "You can only view tasks assigned to other engineers.")
    elif data.phase == "submission":
        if role not in ["admin", "account"]:
            raise HTTPException(403, "Only accountants can update submission")
        if role != "admin" and t.get("assigned_to_accountant_id") and t.get("assigned_to_accountant_id") != user.get("id") and t.get("created_by_user_id") != user.get("id"):
            raise HTTPException(403, "You can only view tasks assigned to other accountants.")
    else:
        raise HTTPException(400, "Invalid phase")
        
    update_fields = {f"{data.phase}_status": data.status}
    
    if data.status == "done":
        if t.get(f"{data.phase}_status") != "done":
            update_fields[f"{data.phase}_completed_at"] = _now()
    else:
        update_fields[f"{data.phase}_completed_at"] = None
        
    result = await db.tasks.find_one_and_update(
        {"id": task_id},
        {"$set": update_fields},
        return_document=True,
        projection={"_id": 0}
    )
    
    # Notify accountants when both site_visit and preparation are newly completed
    if data.status == "done" and data.phase in ["site_visit", "preparation"]:
        if result.get("site_visit_status") == "done" and result.get("preparation_status") == "done":
            if t.get("site_visit_status") != "done" or t.get("preparation_status") != "done":
                accountants = await db.users.find({"role": "account"}).to_list(None)
                for acc in accountants:
                    await _notify_user(
                        user_id=acc["id"],
                        message=f"Structural task '{result.get('work', 'Untitled')}' site visit and preparation are completed.",
                        related_task_id=result["id"]
                    )
                    
    result["sr_no"] = 0
    await _enrich_task(result)
    return result


@api_router.get("/")
async def root():
    return {"message": "Creator Consultant API", "status": "ok"}


# Backup module — Google Drive auto-backup
import backup as backup_module
backup_module.init(
    db,
    collections_to_backup=[
        "projects", "clients", "architects", "payments",
        "audits", "audit_payments", "audit_quote_revisions",
        "offers", "activity_log", "quote_revisions", "counters",
        "documents", "document_types",
        "site_visits", "site_visit_templates", "users", "notifications",
        "push_subscriptions", "app_settings", "company_details",
        "invoices", "receipts", "tasks", "settings", "auth_config",
        "sales_tax_templates", "tax_categories",
    ],
)
api_router.include_router(backup_module.router)


# ---------------------- COMPANY DETAILS ----------------------

async def seed_company_details():
    existing = await db.company_details.find_one({"id": "singleton"})
    if not existing:
        doc = {
            "id": "singleton",
            "name": "CREATOR RCC CONSULTANT LLP",
            "address": "A-001, sidhhivinayak park, Sector No 8A , Plot No-21, Airoli Nr. D Mart,Navi Mumbai 400708, Thane, Maharashtra, 400708",
            "gstin": "27AASFC7539E1Z2",
            "mobile": "9892683460",
            "pan": "AASFC7539E",
            "email": "project@creatorconsultant.net",
            "bank_name": "Kotak Mahindra Bank",
            "bank_account_name": "CREATOR RCC CONSULTANT LLP",
            "bank_ifsc": "KKBK0001360",
            "bank_account_no": "9987076241",
            "bank_branch": "Kotak Mahindra Bank ,SHIVSHANKAR PLAZA I SECTOR EIGHT AIROLI BRANCH",
            "upi_id": "creatorconsultantLLP@kotak",
            "qr_code_url": "",
            "company_logo_url": "",
        }
        await db.company_details.insert_one(doc.copy())
        logger.info("Seeded default company details.")

@api_router.get("/company-details")
async def get_company_details():
    doc = await db.company_details.find_one({"id": "singleton"}, {"_id": 0})
    if not doc:
        doc = {
            "id": "singleton",
            "name": "CREATOR RCC CONSULTANT LLP",
            "address": "A-001, sidhhivinayak park, Sector No 8A , Plot No-21, Airoli Nr. D Mart,Navi Mumbai 400708, Thane, Maharashtra, 400708",
            "gstin": "27AASFC7539E1Z2",
            "mobile": "9892683460",
            "pan": "AASFC7539E",
            "email": "project@creatorconsultant.net",
            "bank_name": "Kotak Mahindra Bank",
            "bank_account_name": "CREATOR RCC CONSULTANT LLP",
            "bank_ifsc": "KKBK0001360",
            "bank_account_no": "9987076241",
            "bank_branch": "Kotak Mahindra Bank ,SHIVSHANKAR PLAZA I SECTOR EIGHT AIROLI BRANCH",
            "upi_id": "creatorconsultantLLP@kotak",
            "qr_code_url": "",
            "company_logo_url": "",
        }
        await db.company_details.insert_one(doc.copy())
        doc.pop("_id", None)
    return doc

@api_router.put("/company-details")
async def update_company_details(data: CompanyDetailsIn):
    update_data = data.model_dump()
    result = await db.company_details.find_one_and_update(
        {"id": "singleton"},
        {"$set": update_data},
        return_document=True,
        projection={"_id": 0},
    )
    if not result:
        raise HTTPException(404, "Company details not found")
    return result

@api_router.post("/company-details/uploads")
async def upload_company_asset(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(400, "Missing filename")
    ext = (file.filename.rsplit(".", 1)[-1] or "jpg").lower()
    if ext not in {"jpg", "jpeg", "png", "webp", "pdf"}:
        raise HTTPException(400, "Only images or PDF files are allowed")
    fname = f"company_asset_{secrets.token_urlsafe(8)}.{ext}"
    content_type = file.content_type or ("application/pdf" if ext == "pdf" else f"image/{ 'jpeg' if ext == 'jpg' else ext }")
    data = await file.read()
    if not data:
        raise HTTPException(400, "Empty upload")
    
    await _photo_bucket.upload_from_stream(
        fname, io.BytesIO(data), metadata={"content_type": content_type},
    )
    return {"url": f"/api/uploads/company/{fname}", "filename": fname}

@auth_public_router.get("/uploads/company/{filename}")
async def serve_company_asset(filename: str):
    try:
        stream = await _photo_bucket.open_download_stream_by_name(filename)
        ct = (getattr(stream, "metadata", None) or {}).get("content_type") or "image/jpeg"

        async def gen():
            try:
                while True:
                    chunk = await stream.readchunk()
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        return StreamingResponse(
            gen(),
            media_type=ct,
        )
    except Exception:
        raise HTTPException(404, "File not found")


@api_router.post("/files/upload")
async def upload_generic_file(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(400, "Missing filename")
    ext = (file.filename.rsplit(".", 1)[-1] or "bin").lower()
    fname = f"file_{secrets.token_urlsafe(12)}_{file.filename}"
    content_type = file.content_type or "application/octet-stream"
    data = await file.read()
    if not data:
        raise HTTPException(400, "Empty upload")
    
    await _photo_bucket.upload_from_stream(
        fname, io.BytesIO(data), metadata={"content_type": content_type, "original_filename": file.filename},
    )
    return {"url": f"/api/uploads/files/{fname}", "filename": file.filename, "size": len(data)}


@auth_public_router.get("/uploads/files/{filename}")
async def serve_generic_file(filename: str):
    try:
        stream = await _photo_bucket.open_download_stream_by_name(filename)
        ct = (getattr(stream, "metadata", None) or {}).get("content_type") or "application/octet-stream"

        async def gen():
            try:
                while True:
                    chunk = await stream.readchunk()
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        return StreamingResponse(
            gen(),
            media_type=ct,
            headers={"Content-Disposition": f'inline; filename="{filename}"'}
        )
    except Exception:
        raise HTTPException(404, "File not found")


# ---------------------- INVOICES ----------------------

def num_to_words_indian(number: float) -> str:
    whole = int(number)
    frac = int(round((number - whole) * 100))
    
    if whole == 0 and frac == 0:
        return "Zero Rupees Only"
    
    units = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
             "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
    tens = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]
    
    def _convert_below_thousand(n):
        if n == 0:
            return ""
        elif n < 20:
            return units[n]
        elif n < 100:
            return tens[n // 10] + (" " + units[n % 10] if n % 10 != 0 else "")
        else:
            return units[n // 100] + " Hundred" + (" and " + _convert_below_thousand(n % 100) if n % 100 != 0 else "")

    def _helper(n):
        words = []
        if n >= 10000000: # Crore
            crore = n // 10000000
            words.append(_convert_below_thousand(crore) + " Crore")
            n %= 10000000
        if n >= 100000: # Lakh
            lakh = n // 100000
            words.append(_convert_below_thousand(lakh) + " Lakh")
            n %= 100000
        if n >= 1000: # Thousand
            thousand = n // 1000
            words.append(_convert_below_thousand(thousand) + " Thousand")
            n %= 1000
        if n > 0:
            words.append(_convert_below_thousand(n))
        return " ".join(words)

    whole_words = _helper(whole).strip() if whole > 0 else "Zero"
    result = whole_words + " Rupees"
    
    if frac > 0:
        frac_words = ""
        if frac < 20:
            frac_words = units[frac]
        else:
            frac_words = tens[frac // 10] + (" " + units[frac % 10] if frac % 10 != 0 else "")
        result += f" and {frac_words.strip()} Paise"
        
    return result + " Only"


from datetime import datetime
def _get_financial_year(dt: datetime) -> str:
    if dt.month >= 4:
        return f"{dt.strftime('%y')}/{(dt.year + 1) % 100:02d}"
    else:
        return f"{(dt.year - 1) % 100:02d}/{dt.strftime('%y')}"

_INVOICE_SERIES_DEFAULTS = {
    "tax": {"prefix": "CC-TAX", "pad": 3, "include_month": True, "include_fy": True, "include_project": True},
    "proforma": {"prefix": "CC-PIC", "pad": 3, "include_month": True, "include_fy": True, "include_project": True},
}


async def _invoice_series_config(kind: str) -> dict:
    base = _INVOICE_SERIES_DEFAULTS[kind]
    doc = await db.settings.find_one({"_id": f"invoice_series_{kind}"}) or {}
    return {
        "prefix": (doc.get("prefix") or base["prefix"]).strip().strip("-"),
        "pad": int(doc.get("pad") or base["pad"]),
        "include_month": bool(doc.get("include_month", base["include_month"])),
        "include_fy": bool(doc.get("include_fy", base["include_fy"])),
        "include_project": bool(doc.get("include_project", base["include_project"])),
    }


def _format_invoice_no(cfg: dict, dt: datetime, seq: int, project_name: str = "General") -> str:
    parts = [cfg["prefix"]]
    period = (dt.strftime('%b').upper() if cfg["include_month"] else "") + (_get_financial_year(dt) if cfg["include_fy"] else "")
    if period:
        parts.append(period)
    parts.append(str(seq).zfill(cfg["pad"]))
    if cfg["include_project"]:
        parts.append(str(project_name).strip() or "General")
    return "-".join(parts)


def _invoice_counter_id(kind: str, fy: str) -> str:
    return f"{'tax_invoice' if kind == 'tax' else 'proforma_invoice'}_{fy.replace('/', '_')}"


async def _ensure_invoice_counter(kind: str, fy: str) -> str:
    counter_id = _invoice_counter_id(kind, fy)
    if not await db.counters.find_one({"_id": counter_id}):
        start_seq = 0
        if fy == "26/27":
            legacy = await db.counters.find_one({"_id": "tax_invoice" if kind == "tax" else "proforma_invoice"})
            start_seq = legacy.get("seq", 0) if legacy else 0
        await db.counters.update_one({"_id": counter_id}, {"$setOnInsert": {"seq": start_seq}}, upsert=True)
    return counter_id


async def _next_invoice_no(kind: str, project_name: str = "General", invoice_date: str = "") -> str:
    try:
        dt = datetime.strptime(invoice_date, "%Y-%m-%d")
    except Exception:
        dt = datetime.now()
    counter_id = await _ensure_invoice_counter(kind, _get_financial_year(dt))
    counter = await db.counters.find_one_and_update({"_id": counter_id}, {"$inc": {"seq": 1}}, return_document=True)
    cfg = await _invoice_series_config(kind)
    return _format_invoice_no(cfg, dt, (counter or {}).get("seq", 1), project_name)


async def _next_proforma_no(project_name: str = "General", invoice_date: str = "") -> str:
    return await _next_invoice_no("proforma", project_name, invoice_date)


async def _next_tax_invoice_no(project_name: str = "General", invoice_date: str = "") -> str:
    return await _next_invoice_no("tax", project_name, invoice_date)


@api_router.get("/invoices/series/{kind}")
async def get_invoice_series(kind: str):
    if kind not in _INVOICE_SERIES_DEFAULTS:
        raise HTTPException(404, "Unknown series")
    _deny_engineer()
    cfg = await _invoice_series_config(kind)
    dt = datetime.now()
    fy = _get_financial_year(dt)
    counter_id = await _ensure_invoice_counter(kind, fy)
    seq = ((await db.counters.find_one({"_id": counter_id})) or {}).get("seq", 0)
    return {
        **cfg,
        "kind": kind,
        "fy": fy,
        "month": dt.strftime('%b').upper(),
        "current_seq": seq,
        "next_seq": seq + 1,
        "next_code": _format_invoice_no(cfg, dt, seq + 1, "ProjectName"),
    }


@api_router.put("/invoices/series/{kind}")
async def set_invoice_series(kind: str, payload: dict = Body(...)):
    if kind not in _INVOICE_SERIES_DEFAULTS:
        raise HTTPException(404, "Unknown series")
    _require_admin()
    cfg = await _invoice_series_config(kind)
    new_prefix = str(payload.get("prefix", cfg["prefix"])).strip().strip("-")
    if not new_prefix:
        raise HTTPException(400, "Prefix cannot be empty")
    try:
        new_pad = int(payload.get("pad", cfg["pad"]))
    except (TypeError, ValueError):
        raise HTTPException(400, "pad must be a positive integer")
    if new_pad < 1 or new_pad > 6:
        raise HTTPException(400, "pad must be between 1 and 6")
    new_cfg = {
        "prefix": new_prefix,
        "pad": new_pad,
        "include_month": bool(payload.get("include_month", cfg["include_month"])),
        "include_fy": bool(payload.get("include_fy", cfg["include_fy"])),
        "include_project": bool(payload.get("include_project", cfg["include_project"])),
    }
    dt = datetime.now()
    fy = _get_financial_year(dt)
    counter_id = await _ensure_invoice_counter(kind, fy)
    current_seq = ((await db.counters.find_one({"_id": counter_id})) or {}).get("seq", 0)
    if "next_seq" in payload:
        try:
            next_seq = int(payload["next_seq"])
        except (TypeError, ValueError):
            raise HTTPException(400, "next_seq must be a positive integer")
        if next_seq < 1:
            raise HTTPException(400, "next_seq must be at least 1")
    else:
        next_seq = current_seq + 1
    # Clash check: any existing invoice whose number starts with the new prefix+period+serial
    stem = _format_invoice_no({**new_cfg, "include_project": False}, dt, next_seq)
    import re as _re
    clash = await db.invoices.find_one({"type": kind, "invoice_no": {"$regex": f"^{_re.escape(stem)}(-|$)"}}, {"_id": 0, "invoice_no": 1})
    if clash:
        raise HTTPException(400, f"Invoice {clash['invoice_no']} already uses number {stem}. Pick a different starting serial.")
    await db.settings.update_one({"_id": f"invoice_series_{kind}"}, {"$set": new_cfg}, upsert=True)
    await db.counters.update_one({"_id": counter_id}, {"$set": {"seq": next_seq - 1}}, upsert=True)
    return {"ok": True, **new_cfg, "fy": fy, "next_seq": next_seq, "next_code": _format_invoice_no(new_cfg, dt, next_seq, "ProjectName")}


async def _next_quotation_no(job_sub_type: Optional[str] = None) -> str:
    from datetime import datetime
    year = datetime.now().year
    
    counter_id = f"quotation_{year}"
    counter = await db.counters.find_one_and_update(
        {"_id": counter_id},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    seq = (counter or {}).get("seq", 1)
    
    type_str = "QUOT"
    if job_sub_type and "audit" in job_sub_type.lower():
        type_str = "AUDIT"
        
    return f"STR/{type_str}/{year}/{seq:03d}"


# ----------------- INVOICE FILTER / STATUS HELPERS -----------------

@api_router.get("/settings/accounting-defaults")
async def get_accounting_defaults():
    _deny_engineer()
    doc = await db.settings.find_one({"_id": "accounting_defaults"}) or {}
    acc_id = doc.get("default_accountant_id") or ""
    acc = await db.users.find_one({"id": acc_id}, {"_id": 0, "id": 1, "username": 1, "display_name": 1, "role": 1}) if acc_id else None
    return {"default_accountant_id": acc_id if acc else "", "default_accountant": acc}


@api_router.put("/settings/accounting-defaults")
async def set_accounting_defaults(payload: dict = Body(...)):
    _require_admin()
    acc_id = (payload.get("default_accountant_id") or "").strip()
    if acc_id and not await db.users.find_one({"id": acc_id}):
        raise HTTPException(404, "User not found")
    await db.settings.update_one({"_id": "accounting_defaults"}, {"$set": {"default_accountant_id": acc_id}}, upsert=True)
    return await get_accounting_defaults()

DEFAULT_ENG_WORK_OPTIONS = [
    "Foundation Plan", "Basement Floor Plan", "Plinth Beam Plan", "1st Floor Plan", "2nd Floor Plan",
    "Typical Floor Plan", "Terrace Floor Plan", "Column Details", "UG Tank", "OHT/LMR Details",
    "All Set Drawing for Tender/Submission", "Quantity",
]


@api_router.get("/settings/work-options")
async def get_work_options():
    doc = await db.settings.find_one({"_id": "eng_work_options"}) or {}
    return {"options": doc.get("options") if isinstance(doc.get("options"), list) else DEFAULT_ENG_WORK_OPTIONS}


@api_router.put("/settings/work-options")
async def set_work_options(payload: dict = Body(...)):
    _require_admin()
    raw = payload.get("options") or []
    seen, options = set(), []
    for o in raw:
        s = str(o).strip()
        if s and s.lower() not in seen:
            seen.add(s.lower()); options.append(s)
    await db.settings.update_one({"_id": "eng_work_options"}, {"$set": {"options": options}}, upsert=True)
    return {"options": options}



def _invoice_task_text(inv: dict, amounts: dict) -> tuple:
    kind = "Tax Invoice" if inv.get("type") == "tax" else "Proforma Invoice"
    work = f"Follow up payment — {kind} {inv.get('invoice_no', '')} (₹{amounts['payable']:,.2f})"
    lines = [
        f"Client: {inv.get('client_name') or '-'}",
        f"Invoice date: {inv.get('invoice_date') or '-'}",
        f"Payable: ₹{amounts['payable']:,.2f} | Received: ₹{amounts['received']:,.2f} | Balance: ₹{amounts['balance']:,.2f}",
    ]
    if inv.get("po_no"):
        lines.append(f"PO No: {inv['po_no']}")
    return work, "\n".join(lines)


async def _create_invoice_task(inv: dict, user: Optional[dict]):
    """Auto-create an accounting payment follow-up task for a newly created invoice (skipped if already fully paid)."""
    amounts = _compute_invoice_amounts(inv)
    if amounts["payment_status"] == "paid":
        return
    settings = await db.settings.find_one({"_id": "accounting_defaults"}) or {}
    accountant_id = settings.get("default_accountant_id") or None
    if accountant_id and not await db.users.find_one({"id": accountant_id}):
        accountant_id = None
    work, notes = _invoice_task_text(inv, amounts)
    doc = {
        "id": _new_id(),
        "category": "accounting",
        "project_id": inv.get("project_id") or None,
        "audit_id": None,
        "audit_offer_no": "",
        "site_location": (inv.get("client_address") or "").strip() or "Office",
        "work": work,
        "description": "",
        "notes": notes,
        "contact_name": inv.get("client_name") or "",
        "contact_no": inv.get("client_mobile") or "",
        "start_date": inv.get("invoice_date") or None,
        "due_date": None,
        "follow_up_date": None,
        "site_visit_date": None, "site_visit_status": "todo",
        "submission_date": None, "submission_status": "todo",
        "preparation_date": None, "preparation_status": "todo",
        "assigned_to_user_id": accountant_id,
        "assigned_to_accountant_id": None,
        "invoice_id": inv.get("id"),
        "invoice_no": inv.get("invoice_no", ""),
        "status": "pending",
        "completed_at": None,
        "project_code": "", "audit_code": "",
        "project_name": inv.get("client_name") or "",
        "created_by_user_id": user.get("id") if user else None,
        "created_by_username": user.get("username", "") if user else "",
        "created_at": _now(),
    }
    if inv.get("project_id"):
        p = await db.projects.find_one({"id": inv["project_id"]}, {"_id": 0, "site_location": 1, "project_code": 1, "job_no": 1, "name": 1})
        if p:
            doc["project_name"] = p.get("name") or ""
            doc["job_no"] = p.get("job_no") or ""
            doc["project_code"] = p.get("job_no") or p.get("project_code") or ""
            doc["site_location"] = p.get("site_location") or doc["site_location"]
    await db.tasks.insert_one(doc)
    if accountant_id:
        await _notify_user(user_id=accountant_id, message=f"New invoice to follow up: {work}", related_task_id=doc["id"])


async def _sync_invoice_task(inv: dict, user: Optional[dict] = None):
    """Refresh the linked accounting task; remove it once the invoice is fully paid, recreate if balance reopens."""
    amounts = _compute_invoice_amounts(inv)
    task = await db.tasks.find_one({"invoice_id": inv.get("id")}, {"_id": 0, "id": 1, "status": 1})
    if amounts["payment_status"] == "paid":
        if task:
            await db.tasks.delete_one({"id": task["id"]})
            await db.invoices.update_one({"id": inv["id"]}, {"$set": {"followup_task_closed": True}})
        return
    if not task:
        if inv.get("followup_task_closed"):
            await _create_invoice_task(inv, user)
            await db.invoices.update_one({"id": inv["id"]}, {"$unset": {"followup_task_closed": ""}})
        return
    work, notes = _invoice_task_text(inv, amounts)
    fields = {"work": work, "notes": notes, "invoice_no": inv.get("invoice_no", ""), "project_id": inv.get("project_id") or None}
    if task.get("status") == "done":
        fields["status"] = "pending"
        fields["completed_at"] = None
    await db.tasks.update_one({"id": task["id"]}, {"$set": fields})


async def _run_payment_reminders() -> dict:
    """Nudge accountants about invoice follow-up tasks whose follow-up date has arrived and the invoice is still unpaid."""
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d")
    cursor = db.tasks.find({
        "category": "accounting",
        "invoice_id": {"$nin": [None, ""]},
        "status": {"$nin": ["done", "cancelled"]},
        "follow_up_date": {"$nin": [None, ""], "$lte": today},
    }, {"_id": 0})
    sent = skipped = 0
    admin_ids = None
    async for t in cursor:
        if t.get("reminder_sent_for") == t.get("follow_up_date"):
            skipped += 1
            continue
        inv = await db.invoices.find_one({"id": t["invoice_id"]}, {"_id": 0})
        if not inv:
            continue
        amts = _compute_invoice_amounts(inv)
        if amts["balance"] <= 0:
            skipped += 1
            continue
        kind = "Tax Invoice" if inv.get("type") == "tax" else "Proforma Invoice"
        msg = f"Payment reminder: {kind} {inv.get('invoice_no', '')} — ₹{amts['balance']:,.2f} still due from {inv.get('client_name') or 'client'} (follow-up {t['follow_up_date']})"
        targets = [t["assigned_to_user_id"]] if t.get("assigned_to_user_id") else None
        if not targets:
            if admin_ids is None:
                admin_ids = [u["id"] async for u in db.users.find({"role": "admin"}, {"_id": 0, "id": 1})]
            targets = admin_ids
        for uid in targets:
            await _notify_user(uid, msg, related_task_id=t["id"], title="Payment reminder", url="/accounting-tasks", ntype="payment_reminder")
        await db.tasks.update_one({"id": t["id"]}, {"$set": {"reminder_sent_for": t["follow_up_date"], "last_reminder_at": _now()}})
        sent += 1
    logger.info(f"payment reminders: sent={sent} skipped={skipped} for {today}")
    return {"date": today, "sent": sent, "skipped": skipped}


@api_router.post("/cron/payment-reminders", status_code=202)
async def cron_payment_reminders(request: Request):
    # Cron endpoints must ack 2xx immediately; enqueue/background the actual work.
    expected = os.environ.get("WEBHOOK_CRON_SECRET") or ""
    auth = request.headers.get("Authorization") or ""
    token = auth[7:] if auth.startswith("Bearer ") else ""
    if not expected or not token or not secrets.compare_digest(token, expected):
        raise HTTPException(401, "Unauthorized")
    try:
        body = await request.json() if (await request.body()) else {}
    except Exception:
        raise HTTPException(400, "Invalid JSON body")
    run_id = request.headers.get("X-Webhook-Id") or (body or {}).get("run_id") or _new_id()
    try:
        await db.cron_runs.insert_one({"_id": f"payment-reminders:{run_id}", "created_at": _now()})
    except Exception:
        return {"status": "duplicate", "run_id": run_id}
    asyncio.create_task(_run_payment_reminders())
    return {"status": "accepted", "run_id": run_id}


@api_router.post("/cron/daily-backup", status_code=202)
async def cron_daily_backup(request: Request):
    # Cron endpoints must ack 2xx immediately; enqueue/background the actual work.
    expected = os.environ.get("WEBHOOK_CRON_SECRET") or ""
    auth = request.headers.get("Authorization") or ""
    token = auth[7:] if auth.startswith("Bearer ") else ""
    if not expected or not token or not secrets.compare_digest(token, expected):
        raise HTTPException(401, "Unauthorized")
    try:
        body = await request.json() if (await request.body()) else {}
    except Exception:
        raise HTTPException(400, "Invalid JSON body")
    run_id = request.headers.get("X-Webhook-Id") or (body or {}).get("run_id") or _new_id()
    try:
        await db.cron_runs.insert_one({"_id": f"daily-backup:{run_id}", "created_at": _now()})
    except Exception:
        return {"status": "duplicate", "run_id": run_id}
    asyncio.create_task(backup_module.run_scheduled_email_backup())
    return {"status": "accepted", "run_id": run_id}


def _invoice_base(inv: dict) -> tuple:
    """Return (gross, discount_amount, taxable) for an invoice dict; discount applies before GST."""
    items = inv.get("items") or []
    if items:
        gross = sum(float(it.get("qty", 1.0) or 0) * float(it.get("rate", 0.0) or 0) for it in items)
    else:
        gross = float(inv.get("qty", 1.0) or 0) * float(inv.get("rate", 0.0) or 0)
    dval = float(inv.get("discount_value") or 0)
    if dval <= 0:
        return gross, 0.0, gross
    if (inv.get("discount_type") or "amount") == "percent":
        disc = gross * min(dval, 100.0) / 100.0
    else:
        disc = min(dval, gross)
    disc = round(disc, 2)
    return gross, disc, round(gross - disc, 2)


def _validate_invoice_items(invoice_data: dict) -> None:
    items = invoice_data.get("items") or []
    if len(items) > MAX_INVOICE_ITEMS:
        raise HTTPException(400, f"Maximum {MAX_INVOICE_ITEMS} descriptions allowed per invoice")
    for idx, it in enumerate(items, start=1):
        links = [l for l in (it.get("project_links") or []) if l.get("project_id")]
        it["project_links"] = links
        if not links:
            continue
        seen = set()
        for l in links:
            if l["project_id"] in seen:
                raise HTTPException(400, f"Description {idx}: same project linked twice")
            seen.add(l["project_id"])
            if float(l.get("amount") or 0) < 0:
                raise HTTPException(400, f"Description {idx}: project amount cannot be negative")
        line_total = round(float(it.get("qty", 1) or 0) * float(it.get("rate", 0) or 0), 2)
        alloc = round(sum(float(l.get("amount") or 0) for l in links), 2)
        if abs(alloc - line_total) > 0.5:
            raise HTTPException(400, f"Description {idx}: project amounts (₹{alloc:,.2f}) must add up to the line total (₹{line_total:,.2f})")


def _invoice_project_shares(invoice_data: dict) -> dict:
    """Return {project_id: payable_amount} for a tax invoice. Per-line links win over the invoice-level project."""
    items = invoice_data.get("items") or []
    if not items:
        items = [{"qty": float(invoice_data.get("qty", 1.0) or 0), "rate": float(invoice_data.get("rate", 0.0) or 0)}]
    gross, _, base_value = _invoice_base({**invoice_data, "items": items})
    gst_percent = float(invoice_data.get("gst_percent", 18) or 0)
    tds_percent = float(invoice_data.get("tds_percent", 0) or 0)
    payable = round(base_value + base_value * gst_percent / 100 - (base_value * tds_percent / 100 if tds_percent > 0 else 0), 2)
    taxable_shares: dict = {}
    for it in items:
        for l in (it.get("project_links") or []):
            if l.get("project_id"):
                taxable_shares[l["project_id"]] = taxable_shares.get(l["project_id"], 0.0) + float(l.get("amount") or 0)
    if not taxable_shares:
        if invoice_data.get("project_id"):
            return {invoice_data["project_id"]: (payable, base_value)}
        return {}
    ratio = (payable / gross) if gross else 0.0
    disc_ratio = (base_value / gross) if gross else 0.0
    return {pid: (round(amt * ratio, 2), round(amt * disc_ratio, 2)) for pid, amt in taxable_shares.items() if amt > 0}


async def _sync_invoice_payments(doc: dict, current_user: dict, old_doc: Optional[dict] = None) -> None:
    """Make project payments match a (tax) invoice: one payment per linked project, keyed by invoice_no."""
    inv_no = doc.get("invoice_no") or ""
    if not inv_no:
        return
    existing = await db.payments.find({"invoice_no": inv_no}, {"_id": 0}).to_list(None)
    affected = {p.get("project_id") for p in existing if p.get("project_id")}
    shares = _invoice_project_shares(doc) if doc.get("type") == "tax" else {}
    by_project = {p["project_id"]: p for p in existing if p.get("project_id")}
    for pid, (amount, taxable) in shares.items():
        project = await db.projects.find_one({"id": pid}, {"_id": 0, "project_code": 1})
        if not project:
            continue
        affected.add(pid)
        fields = {"project_id": pid, "project_code": project.get("project_code", ""), "amount": float(amount), "taxable_amount": float(taxable),
                  "payment_date": doc.get("invoice_date", _now()[:10])}
        if pid in by_project:
            await db.payments.update_one({"id": by_project[pid]["id"]}, {"$set": {**fields, "last_edited_by_user_id": current_user.get("id"),
                                                                                   "last_edited_by_username": current_user.get("username"), "last_edited_at": _now()}})
            by_project.pop(pid)
        else:
            payment_doc = {"id": _new_id(), **fields, "notes": "Auto-recorded from Tax Invoice", "invoice_no": inv_no, "created_at": _now()}
            _stamp_edit(payment_doc)
            await db.payments.insert_one(payment_doc)
            await _log_activity(pid, project.get("project_code", ""), "PAYMENT ADDED",
                                f"Amount: ₹ {float(taxable):,.2f} | Note: Auto-recorded from Tax Invoice {inv_no}")
    for stale in by_project.values():
        await db.payments.delete_one({"id": stale["id"]})
    for pid in affected:
        await _recalculate_project_received(pid)


def _compute_invoice_amounts(inv: dict) -> dict:
    """Compute base, payable, received, balance and derived payment_status for an invoice."""
    _, _, base = _invoice_base(inv)
    gst_percent = float(inv.get("gst_percent", 18) or 0)
    tds_percent = float(inv.get("tds_percent", 0) or 0)
    gst_amount = base * (gst_percent / 100)
    tds_amount = base * (tds_percent / 100)
    payable = round(base + gst_amount - tds_amount, 2)
    received = float(inv.get("received_amount", 0) or 0)
    balance = round(payable - received, 2)
    if payable <= 0:
        status = "paid" if received >= 0 else "pending"
    elif balance <= 0.5:  # small tolerance for float rounding
        status = "paid"
    elif received <= 0.5:
        status = "pending"
    else:
        status = "partial"
    return {
        "base": round(base, 2),
        "gst_amount": round(gst_amount, 2),
        "tds_amount": round(tds_amount, 2),
        "payable": payable,
        "received": round(received, 2),
        "balance": balance,
        "payment_status": status,
    }


def _build_invoice_filter_query(
    q: Optional[str] = None,
    type: Optional[str] = None,
    client_id: Optional[str] = None,
    month: Optional[int] = None,
    year: Optional[int] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
) -> dict:
    query: dict = {}
    if type:
        query["type"] = type
    if client_id:
        query["client_id"] = client_id
    # Date range filters (invoice_date is stored as YYYY-MM-DD string, so lex compare works)
    date_query: dict = {}
    if from_date:
        date_query["$gte"] = from_date
    if to_date:
        date_query["$lte"] = to_date
    if month and year:
        try:
            m = int(month); y = int(year)
            start = f"{y:04d}-{m:02d}-01"
            if m == 12:
                end = f"{y+1:04d}-01-01"
            else:
                end = f"{y:04d}-{m+1:02d}-01"
            date_query["$gte"] = start
            date_query["$lt"] = end
        except Exception:
            pass
    elif year and not month:
        try:
            y = int(year)
            date_query.setdefault("$gte", f"{y:04d}-01-01")
            date_query.setdefault("$lt", f"{y+1:04d}-01-01")
        except Exception:
            pass
    if date_query:
        query["invoice_date"] = date_query
    if q:
        s = q.strip()
        query["$or"] = [
            {"invoice_no": {"$regex": s, "$options": "i"}},
            {"client_name": {"$regex": s, "$options": "i"}},
            {"client_company": {"$regex": s, "$options": "i"}},
            {"client_gstin": {"$regex": s, "$options": "i"}},
            {"client_pan": {"$regex": s, "$options": "i"}},
            {"place_of_supply": {"$regex": s, "$options": "i"}},
            {"po_no": {"$regex": s, "$options": "i"}},
            {"items.service_description": {"$regex": s, "$options": "i"}},
        ]
    return query


@api_router.get("/invoices/paginated")
async def list_invoices_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    type: Optional[str] = None,
    client_id: Optional[str] = None,
    payment_status: Optional[str] = None,  # paid | partial | pending
    month: Optional[int] = None,
    year: Optional[int] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
):
    skip = (page - 1) * limit
    query = _build_invoice_filter_query(q, type, client_id, month, year, from_date, to_date)

    # Fetch all matching invoices (for status filter we need to derive per-doc)
    docs_cursor = db.invoices.find(query, {"_id": 0}).sort("created_at", -1)
    all_docs = await docs_cursor.to_list(50000)

    # Attach derived amounts and payment_status
    enriched = []
    for inv in all_docs:
        amt = _compute_invoice_amounts(inv)
        inv_out = {**inv, **{f"_{k}": v for k, v in amt.items()}}
        inv_out["payment_status"] = amt["payment_status"]
        enriched.append(inv_out)

    if payment_status and payment_status.lower() in ("paid", "partial", "pending"):
        enriched = [x for x in enriched if x["payment_status"] == payment_status.lower()]

    # Summary strip
    summary = {
        "count": len(enriched),
        "payable_total": round(sum(x["_payable"] for x in enriched), 2),
        "received_total": round(sum(x["_received"] for x in enriched), 2),
        "balance_total": round(sum(x["_balance"] for x in enriched), 2),
        "paid_count": sum(1 for x in enriched if x["payment_status"] == "paid"),
        "partial_count": sum(1 for x in enriched if x["payment_status"] == "partial"),
        "pending_count": sum(1 for x in enriched if x["payment_status"] == "pending"),
    }

    total = len(enriched)
    items = enriched[skip: skip + limit]
    # Strip helper _ keys before response (client can recompute) but keep payment_status
    cleaned = []
    for it in items:
        clean = {k: v for k, v in it.items() if not k.startswith("_")}
        clean["payable_amount"] = it.get("_payable", 0)
        cleaned.append(clean)
    return {"data": cleaned, "total": total, "summary": summary}


@api_router.get("/quotations/{quotation_id}/connections")
async def get_quotation_connections(quotation_id: str):
    sales_orders = await db.sales_orders.count_documents({"quotation_ref": quotation_id})
    return {
        "sales_order": sales_orders,
        "delivery_note": 0,
        "sales_invoice": 0
    }

class PaginatedSalesOrders(BaseModel):
    data: List[dict]
    total: int

@api_router.get("/sales-orders/paginated", response_model=PaginatedSalesOrders)
async def list_sales_orders_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    q_id: Optional[str] = None,
    q_title: Optional[str] = None,
    q_sales_order_to: Optional[str] = None,
    q_party: Optional[str] = None,
    q_date: Optional[str] = None,
    q_order_type: Optional[str] = None,
    q_assigned_to: Optional[str] = None,
    q_created_by: Optional[str] = None,
    q_tags: Optional[str] = None,
    sortBy: Optional[str] = "created_at",
    sortDir: Optional[str] = "desc",
    status: Optional[str] = None,
    client_id: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    and_clauses = []
    if status:
        query["status"] = status
    if client_id:
        query["client_id"] = client_id
    if q:
        s = q.strip()
        and_clauses.append({"$or": [
            {"id": {"$regex": s, "$options": "i"}},
            {"title": {"$regex": s, "$options": "i"}},
            {"client_name": {"$regex": s, "$options": "i"}},
            {"lead": {"$regex": s, "$options": "i"}},
            {"sales_order_to": {"$regex": s, "$options": "i"}}
        ]})
        
    if filterField and filterVal and filterOp:
        field_map = {
            "ID": "id",
            "Status": "status",
            "Customer Name": "client_name",
            "Grand Total": "grand_total"
        }
        db_field = field_map.get(filterField, filterField)
        val = filterVal
        if db_field == "grand_total":
            try:
                val = float(val)
            except Exception:
                pass
        if filterOp == "Equals":
            query[db_field] = val
        elif filterOp == "Like":
            query[db_field] = {"$regex": str(val), "$options": "i"}
        elif filterOp == ">=":
            query[db_field] = {"$gte": val}
        elif filterOp == "<=":
            query[db_field] = {"$lte": val}

    if q_id:
        qid = q_id.strip()
        and_clauses.append({"$or": [
            {"id": {"$regex": qid, "$options": "i"}}
        ]})
    if q_title:
        qt = q_title.strip()
        and_clauses.append({"$or": [
            {"title": {"$regex": qt, "$options": "i"}},
            {"client_name": {"$regex": qt, "$options": "i"}},
            {"lead": {"$regex": qt, "$options": "i"}},
            {"subject": {"$regex": qt, "$options": "i"}},
            {"id": {"$regex": qt, "$options": "i"}}
        ]})
    if q_sales_order_to:
        and_clauses.append({"$or": [
            {"sales_order_to": {"$regex": q_sales_order_to.strip(), "$options": "i"}},
            {"quotation_to": {"$regex": q_sales_order_to.strip(), "$options": "i"}}
        ]})
    if q_party:
        p = q_party.strip()
        and_clauses.append({"$or": [
            {"client_name": {"$regex": p, "$options": "i"}},
            {"lead": {"$regex": p, "$options": "i"}},
            {"party_name": {"$regex": p, "$options": "i"}}
        ]})
    if q_date:
        d = q_date.strip().replace("/", "-")
        date_patterns = [d]
        parts = d.split("-")
        if len(parts) > 1:
            date_patterns.append("-".join(reversed(parts)))
        and_clauses.append({"$or": [
            {"transaction_date": {"$regex": pat, "$options": "i"}} for pat in set(date_patterns)
        ] + [
            {"created_at": {"$regex": pat, "$options": "i"}} for pat in set(date_patterns)
        ]})
    if q_order_type:
        query["order_type"] = {"$regex": q_order_type.strip(), "$options": "i"}
    if q_assigned_to:
        query["assigned_to"] = {"$regex": q_assigned_to.strip(), "$options": "i"}
    if q_created_by:
        cb = q_created_by.strip()
        and_clauses.append({"$or": [
            {"created_by": {"$regex": cb, "$options": "i"}},
            {"created_by_username": {"$regex": cb, "$options": "i"}}
        ]})
    if q_tags:
        query["tags"] = {"$regex": q_tags.strip(), "$options": "i"}

    if and_clauses:
        if "$and" in query:
            query["$and"].extend(and_clauses)
        else:
            query["$and"] = and_clauses

    sort_field = sortBy if sortBy else "created_at"
    sort_order = -1 if sortDir == "desc" else 1

    total = await db.sales_orders.count_documents(query)
    items = await db.sales_orders.find(query, {"_id": 0}).sort(sort_field, sort_order).skip(skip).limit(limit).to_list(limit)
    return {"data": items, "total": total}

@api_router.get("/sales-orders/{so_id}")
async def get_sales_order(so_id: str):
    doc = await db.sales_orders.find_one({"id": so_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Sales Order not found")
    return doc

async def _next_sales_order_no() -> str:
    from datetime import datetime
    year = datetime.now().year
    prefix = f"SAL-ORD-{year}-"
    last = await db.sales_orders.find_one(
        {"id": {"$regex": f"^{prefix}"}},
        sort=[("id", -1)]
    )
    if not last:
        return f"{prefix}00001"
    last_no = int(last["id"].split("-")[-1])
    return f"{prefix}{last_no + 1:05d}"

@api_router.post("/sales-orders")
@api_router.post("/sales_orders")
async def create_sales_order(data: dict, current_user: dict = Depends(auth_module.get_current_user)):
    so_no = await _next_sales_order_no()
    
    doc = {
        **data,
        "id": so_no,
        "created_at": _now(),
        "updated_at": _now(),
        "created_by_username": current_user.get("name", "Administrator")
    }
    
    if _parse_bool(doc.get("is_lumpsum")):
        for itm in doc.get("items") or []:
            code = itm.get("item_code")
            amt = float(itm.get("amount") or 0)
            if code and amt > 0:
                await db.items.update_one({"item_code": code}, {"$set": {"lumpsum_amount": amt}})
                
    await db.sales_orders.insert_one(doc.copy())
    return doc

@api_router.put("/sales-orders/{so_id}")
@api_router.put("/sales_orders/{so_id}")
async def update_sales_order(so_id: str, data: dict, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.sales_orders.find_one({"id": so_id})
    if not existing:
        raise HTTPException(404, "Sales Order not found")
    
    doc = {
        **data,
        "id": so_id,
        "created_at": existing.get("created_at", _now()),
        "created_by_username": existing.get("created_by_username", "Administrator"),
        "updated_at": _now()
    }
    doc.pop("_id", None)
    
    if _parse_bool(doc.get("is_lumpsum")):
        for itm in doc.get("items") or []:
            code = itm.get("item_code")
            amt = float(itm.get("amount") or 0)
            if code and amt > 0:
                await db.items.update_one({"item_code": code}, {"$set": {"lumpsum_amount": amt}})
                
    await db.sales_orders.replace_one({"id": so_id}, doc)
    return doc

@api_router.delete("/sales-orders/{so_id}")
@api_router.delete("/sales_orders/{so_id}")
async def delete_sales_order(so_id: str, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.sales_orders.find_one({"id": so_id})
    if not existing:
        raise HTTPException(404, "Sales Order not found")
    await db.sales_orders.delete_one({"id": so_id})
    return {"message": "Deleted"}

@api_router.get("/sales_orders")
async def list_sales_orders_all():
    items = await db.sales_orders.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return items

@api_router.get("/sales_orders/{so_id}")
async def get_sales_order_alias(so_id: str):
    return await get_sales_order(so_id)


@api_router.get("/invoices", response_model=List[Invoice])
async def get_invoices():
    docs = await db.invoices.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return docs
@api_router.post("/invoices/bulk-import-b2b")
async def bulk_import_invoices_b2b(type: str = "tax", file: UploadFile = File(...), current_user: dict = Depends(auth_module.get_current_user)):
    if not file.filename.endswith(('.xlsx', '.xls')):
        raise HTTPException(400, "Only Excel files (.xlsx, .xls) are supported.")
    
    content = await file.read()
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        sheets_to_process = [name for name in wb.sheetnames if "b2b" in name.lower() or "b2cl" in name.lower()]
        if not sheets_to_process:
            sheets_to_process = [wb.active.title]
    except Exception as e:
        raise HTTPException(400, f"Failed to read Excel file: {str(e)}")

    imported = 0
    skipped = 0
    
    for sheet_name in sheets_to_process:
        ws = wb[sheet_name]
        is_b2cl = "b2cl" in sheet_name.lower()
        
        header_row_idx = None
        gstin_col = name_col = pos_col = inv_no_col = inv_date_col = taxable_val_col = rate_col = None
        
        for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            for c_idx, cell in enumerate(row):
                val = str(cell).strip().lower() if cell else ""
                if "gstin" in val and "e-commerce" not in val:
                    gstin_col = c_idx
                elif "customer name" in val or "receiver name" in val:
                    name_col = c_idx
                elif "place of supply" in val:
                    pos_col = c_idx
                elif "invoice number" in val:
                    inv_no_col = c_idx
                elif "invoice date" in val:
                    inv_date_col = c_idx
                elif "taxable value" in val:
                    taxable_val_col = c_idx
                elif val == "rate":
                    rate_col = c_idx
            
            if inv_date_col is not None and taxable_val_col is not None:
                if is_b2cl or name_col is not None:
                    header_row_idx = r_idx
                    break
                
        if header_row_idx is None:
            continue
            
        for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
            try:
                if is_b2cl:
                    pos = str(row[pos_col]).strip() if pos_col is not None and len(row) > pos_col and row[pos_col] else ""
                    if not pos or pos.lower() == "none" or "total" in pos.lower():
                        continue
                    name = f"Unregistered Customer - {pos}"
                    gstin = ""
                else:
                    name = str(row[name_col]).strip() if name_col is not None and len(row) > name_col and row[name_col] else ""
                    if not name or name.lower() == "none" or "total" in name.lower():
                        continue
                    gstin = str(row[gstin_col]).strip() if gstin_col is not None and len(row) > gstin_col and row[gstin_col] else ""
                    if gstin.lower() == "none": gstin = ""
                    
                inv_date = str(row[inv_date_col]).strip() if inv_date_col is not None and len(row) > inv_date_col and row[inv_date_col] else ""
                if not inv_date or inv_date.lower() == "none" or "total" in inv_date.lower():
                    continue
                    
                try:
                    if isinstance(row[inv_date_col], datetime):
                        parsed_date = row[inv_date_col].strftime("%Y-%m-%d")
                    else:
                        parsed_date = datetime.strptime(inv_date.split()[0], "%d-%b-%Y").strftime("%Y-%m-%d")
                except Exception:
                    parsed_date = _now().split("T")[0]
                    
                rate_val = 18.0
                if rate_col is not None and len(row) > rate_col and row[rate_col]:
                    try:
                        rate_val = float(str(row[rate_col]).strip())
                    except ValueError:
                        pass
                        
                taxable_val = 0.0
                if taxable_val_col is not None and len(row) > taxable_val_col and row[taxable_val_col]:
                    try:
                        taxable_val = float(str(row[taxable_val_col]).strip())
                    except ValueError:
                        pass
                        
                if taxable_val <= 0:
                    continue
                    
                inv_no = str(row[inv_no_col]).strip() if inv_no_col is not None and len(row) > inv_no_col and row[inv_no_col] else ""
                if not inv_no or inv_no.lower() == "none":
                    prefix = "B2CL" if is_b2cl else "B2B"
                    if type == "proforma":
                        prefix = "PRO"
                    inv_no = f"{prefix}-{_new_id()[:6].upper()}"
                    
                dup_inv = await db.invoices.find_one({"invoice_no": inv_no})
                if dup_inv:
                    skipped += 1
                    continue
                
                import re
                safe_name = re.escape(name)
                client = await db.clients.find_one({"name": {"$regex": f"^{safe_name}$", "$options": "i"}})
                if not client:
                    client_id = _new_id() if type == "tax" else ""
                    client = {
                        "name": name,
                        "gstin": gstin,
                        "place_of_supply": pos if is_b2cl else "",
                        "pan": gstin[2:12] if len(gstin) >= 12 else "",
                        "phone": "",
                        "email": "",
                        "company": name,
                        "address": "",
                        "id": client_id,
                        "created_at": _now()
                    }
                    if type == "tax":
                        _stamp_edit(client)
                        await db.clients.insert_one(client)
                else:
                    client_id = client["id"]
                    
                invoice_id = _new_id()
                
                effective_type = type
                if "CC / ARL" in inv_no.upper() or "CC/ARL" in inv_no.upper():
                    effective_type = "tax"
                elif "CC / PIC" in inv_no.upper() or "CC/PIC" in inv_no.upper():
                    effective_type = "proforma"
    
                doc = {
                    "type": effective_type,
                    "invoice_date": parsed_date,
                    "expiry_date": "",
                    "hsn_code": "998332",
                    "client_id": client_id,
                    "client_name": client["name"],
                    "client_address": client.get("address", ""),
                    "client_gstin": client.get("gstin", ""),
                    "client_mobile": client.get("phone", ""),
                    "client_pan": client.get("pan", ""),
                    "place_of_supply": client.get("place_of_supply", ""),
                    "service_description": "Professional Services",
                    "qty": 1.0,
                    "rate": taxable_val,
                    "gst_percent": rate_val,
                    "tds_percent": 10.0,
                    "tds_section": "194J",
                    "received_amount": 0.0,
                    "id": invoice_id,
                    "invoice_no": inv_no,
                    "created_by_user_id": current_user.get("id"),
                    "created_by_username": current_user.get("username"),
                    "created_at": _now()
                }
                await db.invoices.insert_one(doc)
                imported += 1
            except Exception as e:
                print(f"Row skipped due to error: {e}")
                skipped += 1
            
    if imported == 0 and skipped == 0:
        raise HTTPException(400, "Could not find valid B2B or B2CL invoice data to import.")
        
    return {"imported": imported, "skipped": skipped, "message": f"Successfully imported {imported} invoices. Skipped {skipped} duplicates."}


@api_router.post("/invoices", response_model=Invoice)
async def create_invoice(data: InvoiceIn, current_user: dict = Depends(auth_module.get_current_user)):
    invoice_data = data.model_dump()
    invoice_data.pop("invoice_no", None)
    _validate_invoice_items(invoice_data)
    invoice_data["place_of_supply"] = format_place_of_supply(invoice_data.get("place_of_supply"), invoice_data.get("client_gstin"))
    
    project_name = "General"
    if invoice_data.get("project_id"):
        project = await db.projects.find_one({"id": invoice_data["project_id"]}, {"name": 1})
        if project and project.get("name"):
            project_name = project["name"]
            
    inv_date = invoice_data.get("invoice_date", "")

    if invoice_data["type"] == "proforma":
        invoice_no = await _next_proforma_no(project_name, inv_date)
    else:
        invoice_no = await _next_tax_invoice_no(project_name, inv_date)
        
    invoice_id = _new_id()
    doc = {
        **invoice_data,
        "id": invoice_id,
        "invoice_no": invoice_no,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    
    await db.invoices.insert_one(doc.copy())
    try:
        await _create_invoice_task(doc, current_user)
    except Exception as e:
        logger.error(f"Auto accounting task failed for invoice {invoice_no}: {e}")
    
    # Auto-update client in db
    if invoice_data["client_id"]:
        update_fields = {}
        if invoice_data.get("client_gstin"):
            update_fields["gstin"] = invoice_data["client_gstin"]
        if invoice_data.get("client_pan"):
            update_fields["pan"] = invoice_data["client_pan"]
        if invoice_data.get("place_of_supply"):
            update_fields["place_of_supply"] = invoice_data["place_of_supply"]
            
        if update_fields:
            await db.clients.update_one(
                {"id": invoice_data["client_id"]},
                {"$set": update_fields}
            )
            
    # Auto-record payment(s) if this is a tax invoice linked to project(s)
    try:
        await _sync_invoice_payments(doc, current_user)
    except Exception as e:
        logger.error(f"Payment sync failed for invoice {invoice_no}: {e}")

    doc.pop("_id", None)
    return doc


@api_router.get("/invoices/export/excel")
async def export_invoices_excel(
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    q: Optional[str] = None,
    type: Optional[str] = "tax",
    client_id: Optional[str] = None,
    payment_status: Optional[str] = None,
    month: Optional[int] = None,
    year: Optional[int] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
):
    # Backward-compat: legacy start_date/end_date map to from_date/to_date
    if start_date and not from_date:
        from_date = start_date
    if end_date and not to_date:
        to_date = end_date

    query = _build_invoice_filter_query(
        q=q, type=(type or "tax"), client_id=client_id,
        month=month, year=year, from_date=from_date, to_date=to_date,
    )
    invoices = await db.invoices.find(query, {"_id": 0}).sort("invoice_date", -1).to_list(50000)

    # Apply payment_status filter on derived status
    if payment_status and payment_status.lower() in ("paid", "partial", "pending"):
        wanted = payment_status.lower()
        invoices = [inv for inv in invoices if _compute_invoice_amounts(inv)["payment_status"] == wanted]

    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    import io
    from datetime import datetime
    
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Tax Invoices"
    
    headers = [
        "Invoice No", "Date", "Client Name", "Client GSTIN", "Place of Supply",
        "Project Linked", "Total Base Value (INR)", "GST %", "GST Amount (INR)",
        "TDS %", "TDS Amount (INR)", "Payable Amount (INR)", "Received Amount (INR)",
        "Balance (INR)", "Payment Status"
    ]
    ws.append(headers)
    
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="061A11")
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    for inv in invoices:
        items = inv.get("items", [])
        base_value = _invoice_base({**inv, "items": items})[2]
        gst_percent = float(inv.get("gst_percent", 18))
        gst_amount = base_value * (gst_percent / 100)
        total_amount_with_gst = base_value + gst_amount
        
        tds_percent = float(inv.get("tds_percent", 0))
        tds_amount = base_value * (tds_percent / 100) if tds_percent > 0 else 0
        
        payable_amount = round(total_amount_with_gst - tds_amount, 2)
        received_amount = float(inv.get("received_amount", 0) or 0)
        balance_amount = round(payable_amount - received_amount, 2)
        derived = _compute_invoice_amounts(inv)
        
        ws.append([
            inv.get("invoice_no", ""),
            inv.get("invoice_date", ""),
            inv.get("client_name", ""),
            inv.get("client_gstin", ""),
            inv.get("place_of_supply", ""),
            "Yes" if inv.get("project_id") else "No",
            round(base_value, 2),
            gst_percent,
            round(gst_amount, 2),
            tds_percent,
            round(tds_amount, 2),
            payable_amount,
            received_amount,
            balance_amount,
            derived["payment_status"].title(),
        ])

    for col_idx, col in enumerate(ws.columns, 1):
        max_len = max((len(str(c.value)) for c in col if c.value is not None), default=10)
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = min(max_len + 4, 40)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    
    filename = f"Tax_Invoices_Export_{from_date or 'ALL'}_to_{to_date or 'ALL'}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

@api_router.put("/invoices/{invoice_id}", response_model=Invoice)
async def update_invoice(invoice_id: str, data: InvoiceIn, current_user: dict = Depends(auth_module.get_current_user)):
    invoice_data = data.model_dump()
    _validate_invoice_items(invoice_data)
    
    existing = await db.invoices.find_one({"id": invoice_id})
    if not existing:
        raise HTTPException(404, "Invoice not found")
        
    doc = {
        **existing,
        **invoice_data,
        "place_of_supply": format_place_of_supply(invoice_data.get("place_of_supply"), invoice_data.get("client_gstin")),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    
    inv_no = existing.get("invoice_no", "")
    old_inv_no = inv_no
    requested_no = (invoice_data.pop("invoice_no", None) or "").strip()
    doc.pop("invoice_no", None)
    if requested_no and requested_no != old_inv_no:
        if current_user.get("role") != "admin":
            raise HTTPException(403, "Only an admin can change the invoice number")
        clash = await db.invoices.find_one({"invoice_no": requested_no, "id": {"$ne": invoice_id}}, {"_id": 0, "id": 1})
        if clash:
            raise HTTPException(400, f"Invoice number {requested_no} is already used by another invoice")
        inv_no = requested_no
    t = existing.get("type", invoice_data.get("type", "tax"))
    if "CC / ARL" in inv_no.upper() or "CC/ARL" in inv_no.upper():
        t = "tax"
    elif "CC / PIC" in inv_no.upper() or "CC/PIC" in inv_no.upper():
        t = "proforma"
        
    doc["type"] = t
    doc["invoice_no"] = inv_no
    if existing.get("invoice_date"):
        doc["invoice_date"] = existing["invoice_date"]
    if existing.get("followup_task_closed"):
        doc["followup_task_closed"] = True
    
    await db.invoices.replace_one({"id": invoice_id}, doc)
    try:
        await _sync_invoice_task(doc, current_user)
    except Exception as e:
        logger.error(f"Accounting task sync failed for invoice {inv_no}: {e}")
    if old_inv_no and inv_no != old_inv_no:
        await db.payments.update_many({"invoice_no": old_inv_no}, {"$set": {"invoice_no": inv_no}})
    
    if invoice_data["client_id"]:
        update_fields = {}
        if invoice_data.get("client_gstin"):
            update_fields["gstin"] = invoice_data["client_gstin"]
        if invoice_data.get("client_pan"):
            update_fields["pan"] = invoice_data["client_pan"]
        if invoice_data.get("place_of_supply"):
            update_fields["place_of_supply"] = format_place_of_supply(invoice_data["place_of_supply"], invoice_data.get("client_gstin"))
            
        if update_fields:
            await db.clients.update_one(
                {"id": invoice_data["client_id"]},
                {"$set": update_fields}
            )
            
    # Sync payment record(s) with the (possibly multi-project) invoice
    try:
        await _sync_invoice_payments(doc, current_user, existing)
    except Exception as e:
        logger.error(f"Payment sync failed for invoice {inv_no}: {e}")
    doc.pop("_id", None)
    return doc


@api_router.delete("/invoices/{invoice_id}")
async def delete_invoice(invoice_id: str):
    invoice = await db.invoices.find_one({"id": invoice_id})
    if not invoice:
        raise HTTPException(404, "Invoice not found")
        
    invoice_no = invoice.get("invoice_no", "")
    invoice_type = invoice.get("type", "tax_invoice")
    
    res = await db.invoices.delete_one({"id": invoice_id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Invoice not found")
    await db.tasks.delete_many({"invoice_id": invoice_id, "status": {"$nin": ["done"]}})
        
    # Rollback the counter if this was the very last invoice generated
    import re
    match = re.search(r'(\d+)$', invoice_no)
    if match:
        seq = int(match.group(1))
        counter_id = "proforma" if invoice_type == "proforma" else "tax_invoice"
        counter = await db.counters.find_one({"_id": counter_id})
        if counter and counter.get("seq") == seq:
            await db.counters.update_one({"_id": counter_id}, {"$inc": {"seq": -1}})
    # Also delete the corresponding auto payment record(s) if they exist
    if invoice_no:
        payments = await db.payments.find({"invoice_no": invoice_no}, {"_id": 0}).to_list(None)
        for payment in payments:
            await db.payments.delete_one({"id": payment["id"]})
            if payment.get("project_id"):
                await _recalculate_project_received(payment["project_id"])
                project = await db.projects.find_one({"id": payment["project_id"]}, {"_id": 0})
                if project:
                    await _log_activity(
                        payment["project_id"], project.get("project_code", ""),
                        "PAYMENT DELETED",
                        f"Auto-deleted due to invoice deletion: {invoice_no}"
                    )
            
    return {"ok": True}


async def _build_invoice_document_pdf(invoice: dict) -> bytes:
    cd = await db.company_details.find_one({"id": "singleton"})
    if not cd:
        cd = {
            "name": "CREATOR RCC CONSULTANT LLP",
            "address": "A-001, sidhhivinayak park, Airoli, Navi Mumbai",
            "gstin": "27AASFC7539E1Z2",
            "mobile": "9892683460",
            "pan": "AASFC7539E",
            "email": "project@creatorconsultant.net",
            "bank_name": "Kotak Mahindra Bank",
            "bank_account_name": "CREATOR RCC CONSULTANT LLP",
            "bank_ifsc": "KKBK0001360",
            "bank_account_no": "9987076241",
            "bank_branch": "Airoli Branch",
            "upi_id": "creatorconsultantLLP@kotak",
            "qr_code_url": "",
            "company_logo_url": ""
        }

    is_proforma = invoice.get("type") == "proforma"

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4

    margin = 10 * mm
    printable_width = width - 2 * margin

    # ── Title line ────────────────────────────────────────────────────────
    title_str = "PROFORMA INVOICE" if is_proforma else "TAX INVOICE"
    c.setFont("Roboto-Medium", 10)
    c.drawString(margin, height - 6.5 * mm, title_str)

    if not is_proforma:
        title_w = pdfmetrics.stringWidth(title_str, "Roboto-Medium", 10)
        badge_text = "ORIGINAL FOR RECIPIENT"
        badge_text_w = pdfmetrics.stringWidth(badge_text, "Roboto-Medium", 8.5)
        
        badge_x = margin + title_w + 3 * mm
        badge_y = height - 8 * mm
        badge_w = badge_text_w + 4 * mm
        badge_h = 5 * mm
        
        c.setStrokeColor(colors.HexColor("#84849A"))
        c.setLineWidth(1.0)
        c.roundRect(badge_x, badge_y, badge_w, badge_h, 2, fill=0, stroke=1)
        c.setFillColor(colors.HexColor("#84849A"))
        c.setFont("Roboto-Medium", 8.5)
        c.drawCentredString(badge_x + badge_w / 2, badge_y + 1.5 * mm, badge_text)
        c.setFillColor(colors.black)

    # ── Header box ────────────────────────────────────────────────────────
    y_top = height - 10 * mm
    
    # Pre-calculate to find dynamic header height
    v_split = margin + 98 * mm
    info_x = margin + 24 * mm
    info_max_w = v_split - info_x - 3 * mm
    styles = getSampleStyleSheet()
    addr_style = ParagraphStyle(
        'AddrStyleInv', parent=styles['Normal'], fontName='Roboto',
        fontSize=8.5, leading=10, textColor=colors.black,
    )
    addr_para_tmp = Paragraph(cd.get("address", ""), addr_style)
    _, addr_para_h = addr_para_tmp.wrap(info_max_w, 25 * mm)
    
    _gstin_y = y_top - 8 * mm - addr_para_h - 3 * mm
    _gstin_val_y = _gstin_y - 3.5 * mm
    _pan_y = _gstin_val_y - 3.8 * mm
    _email_y = _pan_y - 4 * mm
    
    header_h = y_top - (_email_y - 5 * mm)
    y_header_bottom = y_top - header_h

    c.setStrokeColor(colors.black)
    c.setLineWidth(1.0)
    c.rect(margin, y_header_bottom, printable_width, header_h, fill=0, stroke=1)

    # Left panel width = 90mm, right panel = 90mm
    v_split = margin + 98 * mm
    c.line(v_split, y_header_bottom, v_split, y_top)

    # ── Logo ──────────────────────────────────────────────────────────────
    logo_path = Path(__file__).parent.parent / "frontend" / "public" / "logo.jpg"
    logo_bytes = None
    logo_is_pdf = False
    logo_url = cd.get("company_logo_url")
    if logo_url:
        logo_bytes = await _load_photo_bytes(logo_url)
        if logo_bytes and logo_bytes.startswith(b'%PDF'):
            logo_is_pdf = True

    logo_size = 18 * mm
    logo_x = margin + 4 * mm
    # Center logo vertically in the 44mm header box
    logo_y = y_header_bottom + (header_h - logo_size) / 2

    if logo_bytes and not logo_is_pdf:
        try:
            logo_img = ImageReader(io.BytesIO(logo_bytes))
            c.drawImage(logo_img, logo_x, logo_y, width=logo_size, height=logo_size,
                        preserveAspectRatio=True, mask='auto')
        except Exception:
            if logo_path.exists():
                try:
                    c.drawImage(str(logo_path), logo_x, logo_y, width=logo_size, height=logo_size,
                                preserveAspectRatio=True)
                except Exception:
                    pass
    elif not logo_is_pdf:
        if logo_path.exists():
            try:
                c.drawImage(str(logo_path), logo_x, logo_y, width=logo_size, height=logo_size,
                            preserveAspectRatio=True)
            except Exception:
                pass

    # ── Company info (left panel, right of logo) ──────────────────────────
    info_x = margin + 24 * mm
    info_max_w = v_split - info_x - 3 * mm   # available width for text

    c.setFillColor(colors.HexColor("#0A6B9F"))
    c.setFont("Roboto-Medium", 10.5)
    c.drawString(info_x, y_top - 5 * mm, cd.get("name", ""))
    c.setFillColor(colors.black)

    # Wrapped address
    styles = getSampleStyleSheet()
    addr_style = ParagraphStyle(
        'AddrStyleInv',
        parent=styles['Normal'],
        fontName='Roboto',
        fontSize=8.5,
        leading=10,
        textColor=colors.black,
    )
    addr_para = Paragraph(cd.get("address", ""), addr_style)
    _, addr_para_h = addr_para.wrap(info_max_w, 25 * mm)
    addr_para.drawOn(c, info_x, y_top - 8 * mm - addr_para_h)

    # GSTIN + Mobile labels and values
    gstin_y = y_top - 8 * mm - addr_para_h - 3 * mm
    c.setFont("Roboto", 8.5)
    c.drawString(info_x, gstin_y, "GSTIN:")
    c.drawString(info_x + 35 * mm, gstin_y, "Mobile:")
    
    gstin_val_y = gstin_y - 3.5 * mm
    c.setFont("Roboto", 8.5)
    c.drawString(info_x, gstin_val_y, cd.get("gstin", ""))
    c.drawString(info_x + 35 * mm, gstin_val_y, cd.get("mobile", ""))

    pan_y = gstin_val_y - 3.8 * mm
    c.setFont("Roboto", 8.5)
    c.drawString(info_x, pan_y, "PAN Number:")
    pan_w = pdfmetrics.stringWidth("PAN Number: ", "Roboto", 8.5)
    c.setFont("Roboto", 8.5)
    c.drawString(info_x + pan_w, pan_y, cd.get("pan", ""))

    email_y = pan_y - 4 * mm
    c.setFont("Roboto", 8.5)
    c.drawString(info_x, email_y, "Email:")
    email_w = pdfmetrics.stringWidth("Email: ", "Roboto", 8.5)
    c.setFont("Roboto", 8.5)
    c.drawString(info_x + email_w, email_y, cd.get("email", ""))

    # ── Right panel: invoice meta ─────────────────────────────────────────
    inv_date_str = ""
    if invoice.get("invoice_date"):
        try:
            inv_date_str = datetime.strptime(invoice["invoice_date"], "%Y-%m-%d").strftime("%d/%m/%Y")
        except Exception:
            inv_date_str = invoice["invoice_date"]

    exp_date_str = ""
    if invoice.get("expiry_date"):
        try:
            exp_date_str = datetime.strptime(invoice["expiry_date"], "%Y-%m-%d").strftime("%d/%m/%Y")
        except Exception:
            exp_date_str = invoice["expiry_date"]

    rp_w = (width - margin) - v_split
    # Push the text down to vertically center it in the 22mm box
    y_meta_top = y_top - 10 * mm

    # Two columns, centered in halves
    c1 = v_split + (rp_w / 4)
    c2 = v_split + (rp_w * 3 / 4)
    
    c.setFont("Roboto-Bold", 10)
    label_no = "Proforma Invoice No." if is_proforma else "Invoice No."
    label_date = "Proforma Date" if is_proforma else "Invoice Date"
    c.drawCentredString(c1, y_meta_top, label_no)
    c.drawCentredString(c2, y_meta_top, label_date)
    
    c.setFont("Roboto", 10)
    
    # Use Paragraph to wrap long invoice numbers
    meta_style = ParagraphStyle('MetaStyle', parent=styles['Normal'], fontName='Roboto', fontSize=10, leading=11, alignment=1)
    
    inv_no_full = invoice.get("invoice_no", "")
    parts = inv_no_full.split("-")
    inv_no_display = "-".join(parts[:4]) if len(parts) >= 4 else inv_no_full
    
    p_inv = Paragraph(inv_no_display, meta_style)
    w, h = p_inv.wrap(rp_w * 0.45, 20 * mm)
    p_inv.drawOn(c, c1 - w/2, y_meta_top - 1.5 * mm - h)
    
    c.drawCentredString(c2, y_meta_top - 5 * mm, inv_date_str)

    # Horizontal divider in right panel below invoice no / date
    y_split_line = y_top - 22 * mm
    c.setLineWidth(1.0)
    c.line(v_split, y_split_line, width - margin, y_split_line)

    # HSN CODE | PO NO | PAN NO — three sub-columns in lower part of right panel
    v_pan_split = v_split + (rp_w / 2)

    c1_hsn = v_split + (rp_w * 1 / 6)
    c2_po  = v_split + (rp_w * 3 / 6)
    c3_pan = v_split + (rp_w * 5 / 6)

    h2 = header_h - 22 * mm
    y_meta_bottom_top = y_split_line - (h2 / 2 - 2 * mm)

    c.setFont("Roboto-Bold", 9)
    c.drawCentredString(c1_hsn, y_meta_bottom_top, "HSN CODE")
    c.drawCentredString(c2_po, y_meta_bottom_top, "PO NO")
    c.drawCentredString(c3_pan, y_meta_bottom_top, "PAN NO")

    c.setFont("Roboto", 9)
    c.drawCentredString(c1_hsn, y_meta_bottom_top - 5 * mm, invoice.get("hsn_code", "998332") or "-")
    c.drawCentredString(c2_po, y_meta_bottom_top - 5 * mm, invoice.get("po_no") or "-")
    c.drawCentredString(c3_pan, y_meta_bottom_top - 5 * mm, cd.get("pan", "") or "-")

    # ── Bill To block ─────────────────────────────────────────────────────
    y_billto = y_header_bottom
    bx = margin + 2 * mm   # left text offset inside bill-to box

    client_name_str = invoice.get("client_name", "").strip().upper()
    client_company_str = invoice.get("client_company", "").strip().upper()
    y_pos = y_billto - 8.5 * mm
    
    if client_company_str and client_company_str != client_name_str:
        y_address_top = y_pos - 1.5 * mm
    else:
        y_address_top = y_pos - 1.5 * mm

    # Full address — wrapped
    addr_client_style = ParagraphStyle(
        'ClientAddrStyleInv',
        parent=styles['Normal'],
        fontName='Roboto',
        fontSize=8.5,
        leading=10,
        textColor=colors.black,
    )
    client_addr = invoice.get("client_address", "")
    addr_client_para = Paragraph(f"Address:  {client_addr}", addr_client_style)
    _, addr_client_h = addr_client_para.wrap(printable_width - 4 * mm, 14 * mm)

    gstin_row_y = y_address_top - addr_client_h - 4.5 * mm # space adjusted to match GSTIN/Mobile row
    mob_row_y = gstin_row_y - 4.5 * mm

    # Dynamically calculate the box height
    y_billto_bottom = mob_row_y - 2.5 * mm
    billto_h = y_billto - y_billto_bottom

    c.setLineWidth(1.0)
    c.rect(margin, y_billto_bottom, printable_width, billto_h, fill=0, stroke=1)

    c.setFillColor(colors.black)
    c.setFont("Roboto", 9)
    c.drawString(bx, y_billto - 3.5 * mm, "BILL TO")

    c.setFont("Roboto-Bold", 8.5)   # client / company name in bold
    if client_company_str and client_company_str != client_name_str:
        c.drawString(bx, y_pos, client_company_str)
    else:
        c.drawString(bx, y_pos, client_company_str or client_name_str)

    addr_client_para.drawOn(c, bx, y_address_top - addr_client_h)

    # GSTIN row
    c.setFont("Roboto", 8.5)
    c.drawString(bx, gstin_row_y, "GSTIN:")
    gstin_w = pdfmetrics.stringWidth("GSTIN: ", "Roboto", 8.5)
    c.setFont("Roboto", 8.5)
    c.drawString(bx + gstin_w, gstin_row_y, invoice.get("client_gstin") or "\u2014")
    
    # Left texts of both rows, so the second column starts clear of the longer one
    gstin_text = invoice.get("client_gstin") or "\u2014"
    mob_text = invoice.get("client_mobile") or "\u2014"
    mob_w = pdfmetrics.stringWidth("Mobile: ", "Roboto", 8.5)
    left_end = max(
        gstin_w + pdfmetrics.stringWidth(gstin_text, "Roboto", 8.5),
        mob_w + pdfmetrics.stringWidth(mob_text, "Roboto", 8.5),
    )
    # Second column: 40 mm as before, pushed right only if a long value needs it
    col2_x = bx + max(40 * mm, left_end + 6 * mm)

    c.setFont("Roboto", 8.5)
    c.drawString(col2_x, gstin_row_y, "Place of Supply:")
    pos_w = pdfmetrics.stringWidth("Place of Supply: ", "Roboto", 8.5)
    c.setFont("Roboto", 8.5)
    pos = invoice.get("place_of_supply") or "\u2014"
    c.drawString(col2_x + pos_w, gstin_row_y, format_place_of_supply(pos, invoice.get("client_gstin")))

    # Mobile / PAN row (PAN lines up under Place of Supply)
    c.setFont("Roboto", 8.5)
    c.drawString(bx, mob_row_y, "Mobile:")
    c.setFont("Roboto", 8.5)
    c.drawString(bx + mob_w, mob_row_y, mob_text)
    
    c.setFont("Roboto", 8.5)
    c.drawString(col2_x, mob_row_y, "PAN Number:")
    bill_pan_w = pdfmetrics.stringWidth("PAN Number: ", "Roboto", 8.5)
    c.setFont("Roboto", 8.5)
    c.drawString(col2_x + bill_pan_w, mob_row_y, invoice.get("client_pan") or "\u2014")

    # ── Services table ────────────────────────────────────────────────────
    # Column widths (all in pts): matching user requested layout
    sno_w    = 14.0 * mm
    svc_w    = 102.1 * mm
    qty_w    = 14.0 * mm
    rate_w   = 17.6 * mm
    tax_w    = 18.7 * mm
    # col_x[i] = left edge of column i+1 (= right edge of column i)
    col_x = [
        margin + sno_w,
        margin + sno_w + svc_w,
        margin + sno_w + svc_w + qty_w,
        margin + sno_w + svc_w + qty_w + rate_w,
        margin + sno_w + svc_w + qty_w + rate_w + tax_w,
    ]
    # amount col right edge = width - margin

    # ── Compute amounts ───────────────────────────────────────────────────
    items = invoice.get("items", [])
    if not items:
        # Fallback for old invoices
        items = [{
            "service_description": invoice.get("service_description", ""),
            "qty": float(invoice.get("qty", 1.0)),
            "rate": float(invoice.get("rate", 0.0))
        }]

    gross_value, discount_amount, base_taxable = _invoice_base({**invoice, "items": items})
    gst_percent      = float(invoice.get("gst_percent", 18.0))
    tax_amount       = base_taxable * (gst_percent / 100.0)
    cgst_amount      = tax_amount / 2.0
    sgst_amount      = tax_amount / 2.0
    is_igst          = _resolve_gst_type(invoice) == "igst"
    total_amount_with_gst = base_taxable + tax_amount

    tds_percent      = float(invoice.get("tds_percent", 10.0))
    tds_amount       = base_taxable * (tds_percent / 100.0)
    payable_amount   = total_amount_with_gst - tds_amount
    received_amount  = float(invoice.get("received_amount", 0.0))
    balance_amount   = payable_amount - received_amount
    
    n_math_rows = 4 if tds_amount > 0 else 3

    y_table = y_billto_bottom

    # Bottom blocks (TOTAL row + math + HSN + words + footer) are anchored at the bottom margin of the LAST page
    required_bottom_space = 85 + 30 + 42 + (2 * mm)
    required_bottom_space += 21 * n_math_rows
    y_table_bottom_last = margin + required_bottom_space

    hdr_h = 22
    mid_sno   = margin + sno_w / 2
    mid_svc   = margin + sno_w + svc_w / 2
    mid_qty   = col_x[1] + qty_w / 2
    mid_rate  = col_x[2] + rate_w / 2
    mid_tax   = col_x[3] + tax_w / 2
    mid_amt   = col_x[4] + (width - margin - col_x[4]) / 2
    amt_w_avail = (width - margin) - col_x[4]

    desc_style = ParagraphStyle(
        'InvDescStyle',
        parent=styles['Normal'],
        fontName='Roboto',
        fontSize=9,
        leading=12,
        textColor=colors.black,
    )

    def _draw_scaled_right(cv, x, y, text, max_w, font="Roboto", base_size=9):
        sz = base_size
        while pdfmetrics.stringWidth(text, font, sz) > max_w and sz > 4.0:
            sz -= 0.5
        cv.setFont(font, sz)
        cv.drawRightString(x, y, text)
        cv.setFont(font, base_size)

    def _draw_scaled_center(cv, x, y, text, max_w, font="Roboto", base_size=9):
        sz = base_size
        while pdfmetrics.stringWidth(text, font, sz) > max_w and sz > 4.0:
            sz -= 0.5
        cv.setFont(font, sz)
        cv.drawCentredString(x, y, text)
        cv.setFont(font, base_size)

    display_items = list(items)
    if discount_amount > 0:
        disc_label = (f"Discount ({float(invoice.get('discount_value') or 0):g}%)"
                      if (invoice.get("discount_type") or "amount") == "percent" else "Discount")
        display_items.append({"service_description": disc_label, "qty": 1.0, "rate": -discount_amount, "_discount": True})

    # Pre-measure every row so we can paginate (up to 30 descriptions)
    measured = []
    for idx, item in enumerate(display_items):
        p = Paragraph(item.get("service_description", ""), desc_style)
        p.wrap(svc_w - 4 * mm, 260)
        measured.append((idx, item, p, max(max(p.height, 12) + 15, 30)))

    cont_top = height - 22 * mm            # table top on continuation pages
    floor_last = y_table_bottom_last + hdr_h + 2  # TOTAL row sits right below the last data row
    floor_cont = margin + 12 * mm
    pages = []
    remaining = list(measured)
    start_y = y_table - 45
    while True:
        y = start_y
        page_rows = []
        while remaining and (y - remaining[0][3] + 13) >= floor_cont:
            page_rows.append(remaining.pop(0))
            y -= page_rows[-1][3]
        if not remaining:
            while len(page_rows) > 1 and (y + 13) < floor_last:
                r = page_rows.pop()
                remaining.insert(0, r)
                y += r[3]
        if not page_rows and remaining:
            page_rows.append(remaining.pop(0))
            y -= page_rows[-1][3]
        pages.append((page_rows, y))
        if not remaining:
            break
        start_y = cont_top - 45
    total_pages = len(pages)

    def _draw_table_frame(top, bottom):
        c.setStrokeColor(colors.black)
        c.setLineWidth(1.0)
        c.rect(margin, bottom, printable_width, top - bottom, fill=0, stroke=1)
        y_hdr_bottom = top - hdr_h
        c.setFillColor(colors.HexColor("#CFE9FA"))
        c.rect(margin, y_hdr_bottom, printable_width, hdr_h, fill=1, stroke=0)
        c.setStrokeColor(colors.black)
        c.setLineWidth(1.0)
        c.line(margin, y_hdr_bottom, width - margin, y_hdr_bottom)
        for x in col_x:
            c.line(x, bottom, x, top)
        c.setFillColor(colors.black)
        c.setFont("Roboto", 9)
        y_hdr_text = top - 14
        c.drawCentredString(mid_sno,  y_hdr_text, "S.NO.")
        c.drawCentredString(mid_svc,  y_hdr_text, "SERVICES")
        c.drawCentredString(mid_qty,  y_hdr_text, "QTY.")
        c.drawCentredString(mid_rate, y_hdr_text, "RATE")
        c.drawCentredString(mid_tax,  y_hdr_text, "TAX")
        c.drawCentredString(mid_amt,  y_hdr_text, "AMOUNT")

    def _draw_page_no(page_no):
        c.setFont("Roboto", 8)
        c.setFillColor(colors.gray)
        c.drawRightString(width - margin, height - 6.5 * mm, f"Page {page_no} of {total_pages}")
        c.setFillColor(colors.black)

    def _draw_cont_header(page_no):
        c.setFont("Roboto-Medium", 10)
        c.drawString(margin, height - 6.5 * mm, f"{title_str} (Contd.)")
        _draw_page_no(page_no)
        top = height - 10 * mm
        box_h = 9 * mm
        c.setStrokeColor(colors.black)
        c.setLineWidth(1.0)
        c.rect(margin, top - box_h, printable_width, box_h, fill=0, stroke=1)
        c.setFillColor(colors.HexColor("#0A6B9F"))
        c.setFont("Roboto-Medium", 10)
        c.drawString(margin + 2 * mm, top - 6 * mm, cd.get("name", ""))
        c.setFillColor(colors.black)
        meta = f"{label_no} {inv_no_display}   |   {label_date} {inv_date_str}   |   Bill To: {client_company_str or client_name_str}"
        _draw_scaled_right(c, width - margin - 2 * mm, top - 6 * mm, meta, max_w=printable_width - 72 * mm, base_size=9)

    if total_pages > 1:
        _draw_page_no(1)

    for pi, (page_rows, y_end) in enumerate(pages):
        is_last = pi == total_pages - 1
        if pi == 0:
            top = y_table
        else:
            c.showPage()
            _draw_cont_header(pi + 1)
            top = cont_top
        bottom = y_table_bottom_last if is_last else (y_end + 13 - 4)
        _draw_table_frame(top, bottom)

        c.setFont("Roboto", 9)
        current_y = top - 45
        for idx, item, p, adv in page_rows:
            item_qty = float(item.get("qty", 1.0))
            item_rate = float(item.get("rate", 0.0))
            item_tax = (item_qty * item_rate) * (gst_percent / 100.0)
            item_total = (item_qty * item_rate) + item_tax
            is_disc_row = bool(item.get("_discount"))

            c.setFillColor(colors.black)
            c.setFont("Roboto", 9)
            text_y = current_y + 6

            if not is_disc_row:
                _draw_scaled_center(c, mid_sno, text_y, str(idx + 1), max_w=sno_w - 2 * mm)

            p.drawOn(c, margin + sno_w + 2 * mm, current_y + 13 - p.height)

            if not is_disc_row:
                _draw_scaled_center(c, mid_qty, text_y, f"{int(item_qty)} PCS", max_w=qty_w - 2 * mm)

            _draw_scaled_right(c, col_x[3] - 2 * mm, text_y, ("- " if is_disc_row else "") + _format_inr(abs(item_rate)), max_w=rate_w - 2 * mm)

            _draw_scaled_right(c, col_x[4] - 2 * mm, text_y, ("- " if is_disc_row else "") + _format_inr(abs(item_tax)), max_w=tax_w - 2 * mm)
            c.setFillColor(BRAND_MUTED)
            _draw_scaled_right(c, col_x[4] - 2 * mm, text_y - 12, f"({int(gst_percent)}%)", max_w=tax_w - 2 * mm, base_size=9)
            c.setFillColor(colors.black)

            _draw_scaled_right(c, width - margin - 2 * mm, text_y, ("- " if is_disc_row else "") + _format_inr(abs(item_total)), max_w=amt_w_avail - 2 * mm)

            current_y -= adv

        if not is_last:
            c.setFont("Roboto", 8)
            c.setFillColor(colors.gray)
            c.drawRightString(width - margin, bottom - 4 * mm, "Continued on next page…")
            c.setFillColor(colors.black)

    y_table_bottom = y_table_bottom_last
    table_h = top - y_table_bottom

    # ── TOTAL row (blue background, at bottom of table) ───────────────────
    y_total_row = y_table_bottom + hdr_h
    c.setFillColor(colors.HexColor("#CFE9FA"))
    c.rect(margin, y_table_bottom, printable_width, hdr_h, fill=1, stroke=0)
    c.setStrokeColor(colors.black)
    c.setLineWidth(1.0)
    c.line(margin, y_total_row, width - margin, y_total_row)
    for x in col_x:
        c.line(x, y_table_bottom, x, y_total_row)

    # Re-draw the table outer border to restore lines covered by header/total row backgrounds
    c.rect(margin, y_table_bottom, printable_width, table_h, fill=0, stroke=1)

    c.setFillColor(colors.black)
    c.setFont("Roboto-Bold", 9)
    # The Y position for text is relative to y_table_bottom (the bottom of this row)
    c.drawRightString(col_x[1] - 3 * mm, y_table_bottom + 6, "TOTAL")
    
    _draw_scaled_center(c, mid_qty, y_table_bottom + 6, f"{int(sum(float(it.get('qty', 1.0)) for it in items))}", max_w=qty_w - 2 * mm, font="Roboto-Bold", base_size=8.5)
    _draw_scaled_right(c, col_x[4] - 2 * mm, y_table_bottom + 6, f"₹ {_format_inr(tax_amount)}", max_w=tax_w - 2 * mm, font="Roboto-Bold", base_size=8.5)
    _draw_scaled_right(c, width - margin - 2 * mm, y_table_bottom + 6, f"₹ {_format_inr(total_amount_with_gst)}", max_w=amt_w_avail - 2 * mm, font="Roboto-Bold", base_size=8.5)

    # ── Math summary (Tax only — full-width rows below table) ─────────────
    # Attach directly to the bottom of the main table
    y_cursor = y_table_bottom

    tds_section = invoice.get("tds_section", "194J")
    math_row_h  = 21

    math_rows = []
    if tds_amount > 0:
        math_rows.append((f"TDS @{tds_percent:g}% {tds_section}", f"- ₹ {_format_inr(tds_amount)}",  False, False))
        
    math_rows.extend([
        ("AMOUNT PAYABLE",                         f"₹ {_format_inr(payable_amount, show_decimals=False)}", False, False),
        ("RECEIVED AMOUNT",                        f"₹ {_format_inr(received_amount)}", False, False),
        ("BALANCE AMOUNT",                         f"₹ {_format_inr(balance_amount)}",  False, False),
    ])

    n_rows        = len(math_rows)
    math_block_h  = math_row_h * n_rows
    y_math_top    = y_cursor
    y_math_bottom = y_math_top - math_block_h

    c.setLineWidth(1.0)
    c.rect(margin, y_math_bottom, printable_width, math_block_h, fill=0, stroke=1)

    y_r = y_math_top
    for label, value, highlighted, bold in math_rows:
        row_bottom = y_r - math_row_h
        if highlighted:
            c.setFillColor(colors.HexColor("#CFE9FA"))
            c.rect(margin, row_bottom, printable_width, math_row_h, fill=1, stroke=0)
            c.setStrokeColor(colors.black)
        
        c.setLineWidth(1.0)
        c.line(margin, row_bottom, width - margin, row_bottom)
        # Continue vertical lines from main table
        for x in col_x:
            c.line(x, row_bottom, x, y_r)

        c.setFillColor(colors.black)
        fn = "Roboto-Medium" if bold else "Roboto"
        c.setFont(fn, 9)
        # Label: right-aligned in SERVICES column (col_x[1])
        lbl_x = col_x[1] - 3 * mm
        # Value: right-aligned in AMOUNT column
        text_y = row_bottom + 6.5
        c.drawRightString(lbl_x, text_y, label)
        
        _draw_scaled_right(c, width - margin - 2 * mm, text_y, value, max_w=amt_w_avail - 2 * mm, font=fn, base_size=9)
        
        y_r -= math_row_h

    y_cursor = y_math_bottom

    # ── HSN Summary Table ─────────────────────────────────────────────────
    # Layout: HSN/SAC(30mm) | Taxable Value(40mm) | CGST(47mm) | SGST(47mm) | Total Tax(rest)
    hsn_h       = 42 # increased height for y-padding
    y_hsn_top   = y_cursor
    y_hsn_bot   = y_hsn_top - hsn_h
    hsn_mid     = y_hsn_bot + hsn_h / 2   # divides header row from data row

    # Blue background for header half
    c.setFillColor(colors.HexColor("#CFE9FA"))
    c.rect(margin, hsn_mid, printable_width, hsn_h / 2, fill=1, stroke=0)

    c.setStrokeColor(colors.black)
    c.setFillColor(colors.black)
    c.setLineWidth(1.0)
    c.rect(margin, y_hsn_bot, printable_width, hsn_h, fill=0, stroke=1)
    c.line(margin, hsn_mid, width - margin, hsn_mid)   # header/data divider

    # Column dividers
    hx = [
        margin + 26.5 * mm,
        margin + 26.5 * mm + 38 * mm,
        margin + 26.5 * mm + 38 * mm + 34.5 * mm,
        margin + 26.5 * mm + 38 * mm + 34.5 * mm + 34.5 * mm,
    ]
    for i, x in enumerate(hx):
        if is_igst and i == 2:
            continue  # IGST uses one merged tax column
        c.line(x, y_hsn_bot, x, y_hsn_top)

    # CGST/SGST sub-dividers and horizontal split (IGST: single merged column hx[1]..hx[3])
    cgst_mid = hx[1] + 10.5 * mm
    sgst_mid = hx[2] + 10.5 * mm
    igst_mid = hx[1] + (hx[3] - hx[1]) / 2
    
    hdr_mid = hsn_mid + (hsn_h / 4)
    # Horizontal line under CGST and SGST
    c.line(hx[1], hdr_mid, hx[3], hdr_mid)
    
    if is_igst:
        c.line(igst_mid, y_hsn_bot, igst_mid, hdr_mid)
    else:
        # Vertical lines for Rate|Amount from bottom up to hdr_mid
        c.line(cgst_mid, y_hsn_bot, cgst_mid, hdr_mid)
        c.line(sgst_mid, y_hsn_bot, sgst_mid, hdr_mid)

    # Header labels (top half)
    y_hdr1 = y_hsn_top - (hsn_h / 4)   # centre of entire header
    y_hdr_cgst = y_hsn_top - (hsn_h / 8) # centre of top quarter
    
    c.setFont("Roboto", 9)
    # Full-height headers
    c.drawCentredString(margin + (hx[0] - margin) / 2,     y_hdr1 - 3.0, "HSN/SAC")
    c.drawCentredString(hx[0] + (hx[1] - hx[0]) / 2,       y_hdr1 - 3.0, "Taxable Value")
    c.drawCentredString(hx[3] + (width - margin - hx[3]) / 2, y_hdr1 - 3.0, "Total Tax Amount")
    
    # Half-height headers
    if is_igst:
        c.drawCentredString(igst_mid, y_hdr_cgst - 3.0, "IGST")
    else:
        c.drawCentredString(hx[1] + (hx[2] - hx[1]) / 2,       y_hdr_cgst - 3.0, "CGST")
        c.drawCentredString(hx[2] + (hx[3] - hx[2]) / 2,       y_hdr_cgst - 3.0, "SGST")

    # Rate / Amount sub-headers — in the second quarter
    c.setFont("Roboto", 9)
    rate_label_y  = hdr_mid - (hsn_h / 8) - 2.5
    if is_igst:
        c.drawCentredString(hx[1] + (igst_mid - hx[1]) / 2, rate_label_y, "Rate")
        c.drawCentredString(igst_mid + (hx[3] - igst_mid) / 2, rate_label_y, "Amount")
    else:
        c.drawCentredString(hx[1] + (cgst_mid - hx[1]) / 2, rate_label_y, "Rate")
        c.drawCentredString(hx[2] + (sgst_mid - hx[2]) / 2, rate_label_y, "Rate")
        c.drawCentredString(cgst_mid + (hx[2] - cgst_mid) / 2, rate_label_y, "Amount")
        c.drawCentredString(sgst_mid + (hx[3] - sgst_mid) / 2, rate_label_y, "Amount")

    # Data row (bottom half)
    y_data = y_hsn_bot + (hsn_h / 2) / 2 - 3.8   # centre of bottom half
    hsn_display = invoice.get("hsn_code") or "-"
    c.setFont("Roboto", 9)
    # HSN data centered
    c.drawCentredString(margin + (hx[0] - margin) / 2,       y_data, hsn_display)
    
    # Taxable value right-aligned
    _draw_scaled_right(c, hx[1] - 2 * mm, y_data, _format_inr(base_taxable), max_w=(hx[1]-hx[0]) - 2 * mm)
    
    if is_igst:
        c.drawCentredString(hx[1] + (igst_mid - hx[1]) / 2, y_data, f"{gst_percent:g}%")
        _draw_scaled_right(c, hx[3] - 2 * mm, y_data, _format_inr(tax_amount), max_w=(hx[3]-igst_mid) - 4 * mm)
    else:
        # Rate centered
        c.drawCentredString(hx[1] + (cgst_mid - hx[1]) / 2,     y_data, f"{gst_percent/2:g}%")
        c.drawCentredString(hx[2] + (sgst_mid - hx[2]) / 2,     y_data, f"{gst_percent/2:g}%")
        
        # Amount right-aligned
        _draw_scaled_right(c, hx[2] - 2 * mm, y_data, _format_inr(cgst_amount), max_w=(hx[2]-hx[1]) - 4 * mm)
        _draw_scaled_right(c, hx[3] - 2 * mm, y_data, _format_inr(sgst_amount), max_w=(hx[3]-hx[2]) - 4 * mm)
    
    # Total tax right-aligned
    _draw_scaled_right(c, width - margin - 2 * mm, y_data, f"₹ {_format_inr(tax_amount)}", max_w=(width - margin - hx[3]) - 2 * mm)

    # ── Total Amount in Words ─────────────────────────────────────────────
    # Attach directly to the bottom of the HSN table
    y_words = y_hsn_bot
    words_h = 30
    y_words_bot = y_words - words_h

    c.setLineWidth(1.0)
    c.rect(margin, y_words_bot, printable_width, words_h, fill=0, stroke=1)
    c.setFont("Roboto-Bold", 9)
    c.drawString(margin + 1 * mm, y_words_bot + words_h - 13, "Total Amount (in words)")
    c.setFont("Roboto", 8)
    c.drawString(margin + 1 * mm, y_words_bot + words_h - 25, num_to_words_indian(total_amount_with_gst))

    # ── Footer ────────────────────────────────────────────────────────────
    # Attach directly to the bottom of the Total Amount block
    y_footer     = y_words_bot
    footer_h     = 85
    y_footer_bot = y_footer - footer_h

    c.setLineWidth(1.0)
    c.rect(margin, y_footer_bot, printable_width, footer_h, fill=0, stroke=1)

    fc1 = margin + 74 * mm    # divides Bank | QR | Signatory
    fc2 = margin + 132 * mm
    c.line(fc1, y_footer_bot, fc1, y_footer)
    c.line(fc2, y_footer_bot, fc2, y_footer)

    fhdr_h = 13   # height of "section title" row at top of footer
    # Remove the horizontal line that separated the headers
    # c.line(margin, y_footer - fhdr_h, width - margin, y_footer - fhdr_h)

    c.setFont("Roboto-Bold", 9)
    c.drawString(margin + 1 * mm, y_footer - 9, "Bank Details")
    # "Payment QR Code" will be drawn separately with a larger font
    # c.drawString(fc2 + 1 * mm,    y_footer - 9, "Signatory Block")

    # Bank detail lines
    bl = 9.5  # bank line height (gives more y-padding)
    c.setFont("Roboto", 8.5)
    lbl_x = margin + 1 * mm
    val_x = margin + 22 * mm # offset to accommodate larger text size of labels
    c.drawString(lbl_x, y_footer - fhdr_h - 1*bl, "Name:")
    c.drawString(val_x, y_footer - fhdr_h - 1*bl, cd.get('bank_account_name',''))
    c.drawString(lbl_x, y_footer - fhdr_h - 2*bl, "IFSC Code:")
    c.drawString(val_x, y_footer - fhdr_h - 2*bl, cd.get('bank_ifsc',''))
    c.drawString(lbl_x, y_footer - fhdr_h - 3*bl, "Account No:")
    c.drawString(val_x, y_footer - fhdr_h - 3*bl, cd.get('bank_account_no',''))
    c.drawString(lbl_x, y_footer - fhdr_h - 4*bl, "Bank:")
    c.drawString(val_x, y_footer - fhdr_h - 4*bl, cd.get('bank_name',''))
    bank_branch = cd.get("bank_branch", "")
    if bank_branch:
        parts = [bank_branch[i:i+24] for i in range(0, len(bank_branch), 24)]
        for bi, bp in enumerate(parts[:4]):
            c.drawString(val_x, y_footer - fhdr_h - (5 + bi) * bl, bp)

    # ── QR section ────────────────────────────────────────────────────────
    qr_sec_x = fc1 + 1.5 * mm
    c.setFont("Roboto-Bold", 9)
    c.drawString(qr_sec_x, y_footer - 9, "Payment QR Code")

    qr_bytes = await _load_photo_bytes(cd.get("qr_code_url"))
    if qr_bytes:
        try:
            qr_image = ImageReader(io.BytesIO(qr_bytes))
            
            qr_size = 18 * mm
            # draw at right edge of the QR section
            qr_x = fc2 - qr_size - 0.5 * mm
            qr_y = y_footer_bot + (footer_h - qr_size) / 2
            c.drawImage(qr_image, qr_x, qr_y, width=qr_size, height=qr_size)
        except Exception:
            pass

    upi_id = cd.get("upi_id", "")
    c.setFont("Roboto", 8)
    c.drawString(qr_sec_x, y_footer - 30, "UPI ID:")
    c.setFont("Roboto", 7.5)
    c.drawString(qr_sec_x, y_footer - 42, upi_id)

    try:
        payment_icons_path = Path(__file__).parent / "assets" / "payment_icons_white.jpg"
        if payment_icons_path.exists():
            c.drawImage(str(payment_icons_path), qr_sec_x, y_footer - 60, width=80, height=5.2, preserveAspectRatio=True)
    except Exception:
        pass

    # Signatory (Only computer generated message)
    c.setFont("Roboto", 8)
    c.setFillColor(colors.gray)
    c.drawRightString(width - margin, y_footer_bot - 4 * mm, "This is computer generated bill,")
    c.drawRightString(width - margin, y_footer_bot - 7 * mm, "signature is not required.")
    c.setFillColor(colors.black)

    c.showPage()
    c.save()
    buf.seek(0)
    pdf_bytes = buf.read()

    # ── Merge PDF logo if logo is a PDF ───────────────────────────────────
    if logo_is_pdf and logo_bytes:
        try:
            from pypdf import PdfReader, PdfWriter, Transformation
            src      = PdfReader(io.BytesIO(pdf_bytes))
            logo_pdf = PdfReader(io.BytesIO(logo_bytes))
            if logo_pdf.pages:
                lp    = logo_pdf.pages[0]
                lw    = float(lp.mediabox.width)
                lh    = float(lp.mediabox.height)
                t     = Transformation().scale(sx=logo_size/lw, sy=logo_size/lh).translate(tx=logo_x, ty=logo_y)
                src.pages[0].merge_transformed_page(lp, t)
                writer = PdfWriter()
                for pg in src.pages:
                    writer.add_page(pg)
                out = io.BytesIO()
                writer.write(out)
                pdf_bytes = out.getvalue()
        except Exception as e:
            logger.error(f"Failed to merge PDF logo: {e}")

    return pdf_bytes



@api_router.get("/invoices/{invoice_id}/pdf")
async def serve_invoice_pdf(invoice_id: str):
    doc = await db.invoices.find_one({"id": invoice_id})
    if not doc:
        raise HTTPException(404, "Invoice not found")
        
    pdf_bytes = await _build_invoice_document_pdf(doc)
    
    inv_no_str = doc.get('invoice_no', 'doc')
    if "-" in inv_no_str:
        parts = inv_no_str.rsplit("-", 1)
        client_name = doc.get("client_name", "Client").strip()
        safe_client = "".join(c if c.isalnum() else "_" for c in client_name)
        inv_no_str = f"{parts[0]}-{safe_client}"
        
    # Replace spaces and slashes so the browser parses the filename correctly
    fn = f"{inv_no_str}.pdf".replace(" ", "_").replace(">", "").replace("/", "-")
    return StreamingResponse(
        io.BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fn}"'}
    )


# ============================================================
# RECEIPTS (Without-Bill Cash / Non-GST Collections)
# ============================================================

async def _next_receipt_no(dt: datetime) -> str:
    fy = _get_financial_year(dt)
    counter_id = f"receipt_{fy.replace('/', '_')}"
    counter = await db.counters.find_one_and_update(
        {"_id": counter_id},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True,
    )
    seq = (counter or {}).get("seq", 1)
    return f"CC-RCP-{fy}-{seq:04d}"


@api_router.get("/receipts", response_model=List[Receipt])
async def list_receipts(
    q: Optional[str] = None,
    client_id: Optional[str] = None,
    month: Optional[int] = None,
    year: Optional[int] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    mode: Optional[str] = None,
):
    query: dict = {}
    if client_id:
        query["client_id"] = client_id
    if mode:
        query["mode"] = mode
    date_query: dict = {}
    if from_date:
        date_query["$gte"] = from_date
    if to_date:
        date_query["$lte"] = to_date
    if month and year:
        try:
            m = int(month); y = int(year)
            start = f"{y:04d}-{m:02d}-01"
            end = f"{y+1:04d}-01-01" if m == 12 else f"{y:04d}-{m+1:02d}-01"
            date_query["$gte"] = start
            date_query["$lt"] = end
        except Exception:
            pass
    elif year and not month:
        try:
            y = int(year)
            date_query.setdefault("$gte", f"{y:04d}-01-01")
            date_query.setdefault("$lt", f"{y+1:04d}-01-01")
        except Exception:
            pass
    if date_query:
        query["date"] = date_query
    if q:
        s = q.strip()
        query["$or"] = [
            {"receipt_no": {"$regex": s, "$options": "i"}},
            {"client_name": {"$regex": s, "$options": "i"}},
            {"description": {"$regex": s, "$options": "i"}},
            {"reference": {"$regex": s, "$options": "i"}},
            {"notes": {"$regex": s, "$options": "i"}},
        ]
    items = await db.receipts.find(query, {"_id": 0}).sort("date", -1).to_list(10000)
    return items


@api_router.post("/receipts", response_model=Receipt)
async def create_receipt(data: ReceiptIn, current_user: dict = Depends(auth_module.get_current_user)):
    try:
        dt = datetime.strptime(data.date, "%Y-%m-%d")
    except Exception:
        dt = datetime.now()
    receipt_no = await _next_receipt_no(dt)
    doc = data.model_dump()
    doc["id"] = _new_id()
    doc["receipt_no"] = receipt_no
    doc["created_by_user_id"] = current_user.get("id") if current_user else None
    doc["created_by_username"] = current_user.get("username", "") if current_user else ""
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    # Auto-fill client name if not provided
    if doc.get("client_id") and not doc.get("client_name"):
        client = await db.clients.find_one({"id": doc["client_id"]}, {"_id": 0, "name": 1})
        if client:
            doc["client_name"] = client.get("name", "")
    if doc.get("project_id") and not doc.get("project_name"):
        project = await db.projects.find_one({"id": doc["project_id"]}, {"_id": 0, "name": 1})
        if project:
            doc["project_name"] = project.get("name", "")
    await db.receipts.insert_one(doc)
    # Mirror as a project payment (so the project Received/Outstanding + Dashboard KPIs stay in sync)
    await _sync_receipt_payment_mirror(doc)
    doc.pop("_id", None)
    return doc


@api_router.put("/receipts/{receipt_id}", response_model=Receipt)
async def update_receipt(receipt_id: str, data: ReceiptIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.receipts.find_one({"id": receipt_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Receipt not found")
    upd = data.model_dump()
    upd["last_edited_by_user_id"] = current_user.get("id") if current_user else None
    upd["last_edited_by_username"] = current_user.get("username", "") if current_user else ""
    upd["last_edited_at"] = datetime.now(timezone.utc).isoformat()
    if upd.get("client_id") and not upd.get("client_name"):
        client = await db.clients.find_one({"id": upd["client_id"]}, {"_id": 0, "name": 1})
        if client:
            upd["client_name"] = client.get("name", "")
    if upd.get("project_id") and not upd.get("project_name"):
        project = await db.projects.find_one({"id": upd["project_id"]}, {"_id": 0, "name": 1})
        if project:
            upd["project_name"] = project.get("name", "")
    await db.receipts.update_one({"id": receipt_id}, {"$set": upd})
    doc = await db.receipts.find_one({"id": receipt_id}, {"_id": 0})
    # Re-sync mirror payment; also recompute the OLD project if it changed
    old_project_id = (existing or {}).get("project_id") or None
    await _sync_receipt_payment_mirror(doc, previous_project_id=old_project_id)
    return doc


@api_router.delete("/receipts/{receipt_id}")
async def delete_receipt(receipt_id: str, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.receipts.find_one({"id": receipt_id}, {"_id": 0})
    if not existing:
        raise HTTPException(404, "Receipt not found")
    # Remove mirror payment and recompute the linked project (if any)
    await db.payments.delete_many({"receipt_ref": receipt_id})
    proj_id = existing.get("project_id") or ""
    if proj_id:
        await _recalculate_project_received(proj_id)
    # Remove attachment from GridFS (if any)
    await _delete_receipt_attachment(existing)
    await db.receipts.delete_one({"id": receipt_id})
    return {"success": True}


# ----------------- RECEIPT ATTACHMENTS (GridFS, same bucket pattern as site visits) -----------------

async def _delete_receipt_attachment(receipt: dict) -> None:
    fname = (receipt or {}).get("attachment_filename") or ""
    if not fname:
        return
    try:
        files = await db["receipt_attachments.files"].find({"filename": fname}, {"_id": 1}).to_list(100)
        for f in files:
            await _receipt_bucket.delete(f["_id"])
    except Exception as e:
        logger.error(f"Failed to delete receipt attachment {fname}: {e}")


@api_router.post("/receipts/{receipt_id}/attachment")
async def upload_receipt_attachment(receipt_id: str, file: UploadFile = File(...), current_user: dict = Depends(auth_module.get_current_user)):
    receipt = await db.receipts.find_one({"id": receipt_id}, {"_id": 0})
    if not receipt:
        raise HTTPException(404, "Receipt not found")
    if not file.filename:
        raise HTTPException(400, "Missing filename")
    ext = (file.filename.rsplit(".", 1)[-1] or "").lower()
    if ext not in {"jpg", "jpeg", "png", "webp", "heic", "heif", "gif", "pdf"}:
        raise HTTPException(400, "Only image files or PDF are allowed")
    data = await file.read()
    if not data:
        raise HTTPException(400, "Empty upload")
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(400, "File too large (max 10 MB)")
    content_type = file.content_type or ("application/pdf" if ext == "pdf" else f"image/{'jpeg' if ext == 'jpg' else ext}")
    # Remove previous attachment first so storage stays clean
    await _delete_receipt_attachment(receipt)
    fname = f"rcpt_{receipt_id}_{secrets.token_urlsafe(8)}.{ext}"
    await _receipt_bucket.upload_from_stream(
        fname, io.BytesIO(data), metadata={"content_type": content_type},
    )
    await db.receipts.update_one(
        {"id": receipt_id},
        {"$set": {
            "attachment_filename": fname,
            "attachment_name": file.filename,
            "attachment_content_type": content_type,
        }},
    )
    return {"attachment_filename": fname, "attachment_name": file.filename}


@api_router.get("/receipts/{receipt_id}/attachment")
async def get_receipt_attachment(receipt_id: str):
    receipt = await db.receipts.find_one({"id": receipt_id}, {"_id": 0, "attachment_filename": 1, "attachment_name": 1, "attachment_content_type": 1})
    if not receipt or not receipt.get("attachment_filename"):
        raise HTTPException(404, "No attachment on this receipt")
    fname = receipt["attachment_filename"]
    try:
        stream = await _receipt_bucket.open_download_stream_by_name(fname)
        ct = receipt.get("attachment_content_type") or (getattr(stream, "metadata", None) or {}).get("content_type") or "application/octet-stream"

        async def gen():
            try:
                while True:
                    chunk = await stream.readchunk()
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    stream.close()
                except Exception:
                    pass

        return StreamingResponse(
            gen(),
            media_type=ct,
            headers={"Content-Disposition": f'inline; filename="{receipt.get("attachment_name") or fname}"'},
        )
    except Exception:
        raise HTTPException(404, "Attachment file not found")


@api_router.delete("/receipts/{receipt_id}/attachment")
async def delete_receipt_attachment(receipt_id: str, current_user: dict = Depends(auth_module.get_current_user)):
    receipt = await db.receipts.find_one({"id": receipt_id}, {"_id": 0})
    if not receipt:
        raise HTTPException(404, "Receipt not found")
    await _delete_receipt_attachment(receipt)
    await db.receipts.update_one(
        {"id": receipt_id},
        {"$set": {"attachment_filename": "", "attachment_name": "", "attachment_content_type": ""}},
    )
    return {"success": True}


async def _sync_receipt_payment_mirror(receipt: dict, previous_project_id: Optional[str] = None) -> None:
    """Keep a mirror row in `payments` collection for a receipt so that a project's
    received/outstanding stays in sync when a Without-Bill receipt is attached to a project.
    Deletes any prior mirror rows for this receipt, then inserts a fresh one if a project is set.
    Finally recomputes affected project totals."""
    receipt_id = receipt.get("id")
    if not receipt_id:
        return
    await db.payments.delete_many({"receipt_ref": receipt_id})
    new_project_id = receipt.get("project_id") or ""
    if new_project_id:
        project = await db.projects.find_one({"id": new_project_id}, {"_id": 0, "project_code": 1})
        mirror = {
            "id": _new_id(),
            "project_id": new_project_id,
            "project_code": (project or {}).get("project_code", ""),
            "amount": float(receipt.get("amount", 0) or 0),
            "payment_date": receipt.get("date", "") or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "notes": f"Without-Bill Receipt {receipt.get('receipt_no','')} — {receipt.get('mode','')}"
                     + (f" — {receipt.get('description') or receipt.get('notes','')}"
                        if (receipt.get('description') or receipt.get('notes')) else ""),
            "invoice_no": receipt.get("receipt_no", ""),
            "receipt_ref": receipt_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        await db.payments.insert_one(mirror)
    # Recompute totals on both affected projects (old + new)
    affected: set = set()
    if previous_project_id:
        affected.add(previous_project_id)
    if new_project_id:
        affected.add(new_project_id)
    for pid in affected:
        await _recalculate_project_received(pid)


# ============================================================
# MONTHLY STATEMENT
# ============================================================

def _month_range(month: int, year: int):
    start = f"{year:04d}-{month:02d}-01"
    if month == 12:
        end = f"{year+1:04d}-01-01"
    else:
        end = f"{year:04d}-{month+1:02d}-01"
    return start, end


async def _build_monthly_statement(month: int, year: int) -> dict:
    start, end = _month_range(month, year)

    # 1) Billed (tax invoices)
    inv_docs = await db.invoices.find(
        {"type": "tax", "invoice_date": {"$gte": start, "$lt": end}}, {"_id": 0}
    ).sort("invoice_date", 1).to_list(10000)
    billed = []
    billed_base_total = 0.0
    billed_gst_total = 0.0
    billed_payable_total = 0.0
    billed_received_total = 0.0
    billed_balance_total = 0.0
    for inv in inv_docs:
        amt = _compute_invoice_amounts(inv)
        billed.append({
            "date": inv.get("invoice_date", ""),
            "invoice_no": inv.get("invoice_no", ""),
            "client_name": inv.get("client_name", ""),
            "base": amt["base"],
            "gst_amount": amt["gst_amount"],
            "payable": amt["payable"],
            "received": amt["received"],
            "balance": amt["balance"],
            "payment_status": amt["payment_status"],
        })
        billed_base_total += amt["base"]
        billed_gst_total += amt["gst_amount"]
        billed_payable_total += amt["payable"]
        billed_received_total += amt["received"]
        billed_balance_total += amt["balance"]

    # 2) Without-Bill Receipts
    receipts_docs = await db.receipts.find(
        {"date": {"$gte": start, "$lt": end}}, {"_id": 0}
    ).sort("date", 1).to_list(10000)
    without_bill = []
    without_bill_total = 0.0
    for r in receipts_docs:
        amt = float(r.get("amount", 0) or 0)
        without_bill.append({
            "id": r.get("id", ""),
            "date": r.get("date", ""),
            "receipt_no": r.get("receipt_no", ""),
            "client_id": r.get("client_id", ""),
            "client_name": r.get("client_name", ""),
            "project_id": r.get("project_id", ""),
            "project_name": r.get("project_name", ""),
            "description": r.get("description", ""),
            "mode": r.get("mode", ""),
            "reference": r.get("reference", ""),
            "notes": r.get("notes", ""),
            "amount": amt,
            "attachment_filename": r.get("attachment_filename", ""),
            "attachment_name": r.get("attachment_name", ""),
        })
        without_bill_total += amt

    # 3) Payments (Project payments collection) — includes invoice-linked payments too
    #    Exclude mirror rows created by Without-Bill receipts (they are appended separately below)
    proj_payments = await db.payments.find(
        {
            "payment_date": {"$gte": start, "$lt": end},
            "$or": [{"receipt_ref": {"$exists": False}}, {"receipt_ref": None}, {"receipt_ref": ""}],
        },
        {"_id": 0},
    ).sort("payment_date", 1).to_list(10000)
    payments = []
    payments_total = 0.0
    for p in proj_payments:
        amt = float(p.get("amount", 0) or 0)
        # Try to enrich client name from project
        client_name = ""
        proj_id = p.get("project_id")
        if proj_id:
            proj = await db.projects.find_one({"id": proj_id}, {"_id": 0, "client_name": 1, "name": 1, "project_code": 1})
            if proj:
                client_name = proj.get("client_name", "")
        payments.append({
            "date": p.get("payment_date", "")[:10],
            "project_code": p.get("project_code", ""),
            "client_name": client_name,
            "invoice_no": p.get("invoice_no", ""),
            "notes": p.get("notes", ""),
            "amount": amt,
            "source": "project",
        })
        payments_total += amt

    # Also include without-bill receipts as payments (grouped separately in totals)
    for r in receipts_docs:
        amt = float(r.get("amount", 0) or 0)
        payments.append({
            "date": r.get("date", ""),
            "project_code": "",
            "client_name": r.get("client_name", ""),
            "invoice_no": r.get("receipt_no", ""),
            "notes": r.get("description", "") or r.get("notes", ""),
            "amount": amt,
            "source": "receipt",
            "mode": r.get("mode", ""),
        })
        payments_total += amt

    # Group payments by mode (receipts only for mode grouping since project payments don't have mode)
    mode_totals: dict = {}
    for r in receipts_docs:
        m = (r.get("mode") or "other").lower()
        mode_totals[m] = mode_totals.get(m, 0.0) + float(r.get("amount", 0) or 0)

    totals = {
        "billed": {
            "count": len(billed),
            "base": round(billed_base_total, 2),
            "gst": round(billed_gst_total, 2),
            "payable": round(billed_payable_total, 2),
            "received": round(billed_received_total, 2),
            "balance": round(billed_balance_total, 2),
        },
        "without_bill": {
            "count": len(without_bill),
            "amount": round(without_bill_total, 2),
        },
        "payments": {
            "count": len(payments),
            "amount": round(payments_total, 2),
            "by_mode": {k: round(v, 2) for k, v in mode_totals.items()},
        },
        "grand_total_collected": round(billed_received_total + without_bill_total, 2),
    }

    return {
        "month": month,
        "year": year,
        "period": {"from": start, "to": end},
        "billed": billed,
        "without_bill": without_bill,
        "payments": sorted(payments, key=lambda x: x.get("date", "")),
        "totals": totals,
    }


def _fy_bounds(fy: str) -> tuple:
    """'2026-27' → ('2026-04-01', '2027-03-31')."""
    try:
        start_year = int(fy.split("-")[0])
    except (ValueError, AttributeError, IndexError):
        raise HTTPException(400, "fy must look like 2026-27")
    return f"{start_year}-04-01", f"{start_year + 1}-03-31"


def _current_fy() -> str:
    d = datetime.now()
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y}-{str(y + 1)[-2:]}"


async def _build_gst_summary(fy: str) -> dict:
    start, end = _fy_bounds(fy)
    invoices = await db.invoices.find(
        {"type": "tax", "invoice_date": {"$gte": start, "$lte": end}}, {"_id": 0}
    ).sort("invoice_date", 1).to_list(None)
    start_year = int(start[:4])
    months = []
    for i in range(12):
        m = (i + 3) % 12 + 1
        y = start_year if m >= 4 else start_year + 1
        months.append({"key": f"{y}-{m:02d}", "label": datetime(y, m, 1).strftime("%b %Y"), "invoice_count": 0,
                       "intra_count": 0, "inter_count": 0, "taxable": 0.0, "cgst": 0.0, "sgst": 0.0, "igst": 0.0,
                       "total_tax": 0.0, "invoice_total": 0.0})
    by_key = {m["key"]: m for m in months}
    rows = []
    for inv in invoices:
        items = inv.get("items") or [{"qty": inv.get("qty", 1), "rate": inv.get("rate", 0)}]
        taxable = _invoice_base({**inv, "items": items})[2]
        gst_pct = float(inv.get("gst_percent", 18) or 0)
        tax = round(taxable * gst_pct / 100.0, 2)
        gtype = _resolve_gst_type(inv)
        cgst = sgst = igst = 0.0
        if gtype == "igst":
            igst = tax
        else:
            cgst = round(tax / 2, 2)
            sgst = round(tax - cgst, 2)
        key = (inv.get("invoice_date") or "")[:7]
        m = by_key.get(key)
        if m:
            m["invoice_count"] += 1
            m["intra_count" if gtype != "igst" else "inter_count"] += 1
            m["taxable"] += taxable; m["cgst"] += cgst; m["sgst"] += sgst; m["igst"] += igst
            m["total_tax"] += tax; m["invoice_total"] += taxable + tax
        rows.append({
            "id": inv.get("id"), "invoice_no": inv.get("invoice_no", ""), "invoice_date": inv.get("invoice_date", ""),
            "client_name": inv.get("client_name", ""), "client_gstin": inv.get("client_gstin", ""),
            "place_of_supply": inv.get("place_of_supply", ""), "gst_type": gtype, "gst_percent": gst_pct,
            "taxable": round(taxable, 2), "cgst": cgst, "sgst": sgst, "igst": igst, "total_tax": tax,
            "invoice_total": round(taxable + tax, 2),
        })
    for m in months:
        for k in ("taxable", "cgst", "sgst", "igst", "total_tax", "invoice_total"):
            m[k] = round(m[k], 2)
    totals = {k: round(sum(m[k] for m in months), 2) for k in ("taxable", "cgst", "sgst", "igst", "total_tax", "invoice_total")}
    totals.update({k: sum(m[k] for m in months) for k in ("invoice_count", "intra_count", "inter_count")})
    return {"fy": fy, "from": start, "to": end, "months": months, "totals": totals, "invoices": rows}


@api_router.get("/reports/gst-summary")
async def get_gst_summary(fy: Optional[str] = None):
    _deny_engineer()
    return await _build_gst_summary(fy or _current_fy())


@api_router.get("/reports/gst-summary/excel")
async def export_gst_summary_excel(fy: Optional[str] = None):
    _deny_engineer()
    data = await _build_gst_summary(fy or _current_fy())
    wb = openpyxl.Workbook()
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="061A11")
    bold = Font(bold=True)

    def _hdr(ws, row, headers):
        ws.append(headers)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=row, column=c); cell.font = header_font; cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")

    def _autosize(ws):
        for idx, col in enumerate(ws.columns, 1):
            width = max((len(str(c.value)) for c in col if c.value is not None), default=10)
            ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = min(width + 2, 45)

    ws = wb.active; ws.title = "Monthly GST"
    ws.append([f"GST Summary — Tax Invoices — FY {data['fy']}"]); ws.cell(row=1, column=1).font = Font(bold=True, size=14)
    ws.append([f"Period: {data['from']} to {data['to']}  |  Generated: {_now()[:10]}"]); ws.append([])
    _hdr(ws, 4, ["Month", "Invoices", "Intra-state", "Inter-state", "Taxable Value", "CGST", "SGST", "IGST", "Total Tax", "Invoice Total"])
    for m in data["months"]:
        ws.append([m["label"], m["invoice_count"], m["intra_count"], m["inter_count"], m["taxable"], m["cgst"], m["sgst"], m["igst"], m["total_tax"], m["invoice_total"]])
    t = data["totals"]
    ws.append(["TOTAL", t["invoice_count"], t["intra_count"], t["inter_count"], t["taxable"], t["cgst"], t["sgst"], t["igst"], t["total_tax"], t["invoice_total"]])
    for c in range(1, 11):
        ws.cell(row=ws.max_row, column=c).font = bold
    _autosize(ws)

    ws2 = wb.create_sheet("Invoice-wise")
    _hdr(ws2, 1, ["Date", "Invoice No", "Client", "GSTIN", "Place of Supply", "GST Type", "GST %", "Taxable Value", "CGST", "SGST", "IGST", "Total Tax", "Invoice Total"])
    for r in data["invoices"]:
        ws2.append([r["invoice_date"], r["invoice_no"], r["client_name"], r["client_gstin"], r["place_of_supply"],
                    "IGST" if r["gst_type"] == "igst" else "CGST+SGST", r["gst_percent"], r["taxable"], r["cgst"], r["sgst"], r["igst"], r["total_tax"], r["invoice_total"]])
    _autosize(ws2)

    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="GST_Summary_FY{data["fy"]}.xlsx"'})


@api_router.get("/reports/monthly-statement")
async def get_monthly_statement(month: int, year: int):
    if not (1 <= month <= 12):
        raise HTTPException(400, "Invalid month")
    return await _build_monthly_statement(month, year)


@api_router.get("/reports/monthly-statement/excel")
async def export_monthly_statement_excel(month: int, year: int):
    if not (1 <= month <= 12):
        raise HTTPException(400, "Invalid month")
    data = await _build_monthly_statement(month, year)
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = openpyxl.Workbook()

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="061A11")
    section_fill = PatternFill("solid", fgColor="D1FAE5")

    def _style_header(ws, ncols):
        for col in range(1, ncols + 1):
            c = ws.cell(row=1, column=col)
            c.font = header_font
            c.fill = header_fill
            c.alignment = Alignment(horizontal="center")

    # Billed
    ws1 = wb.active
    ws1.title = "Billed (Tax Invoices)"
    ws1.append(["Date", "Invoice No", "Client", "Base", "GST", "Payable", "Received", "Balance", "Status"])
    _style_header(ws1, 9)
    for r in data["billed"]:
        ws1.append([r["date"], r["invoice_no"], r["client_name"], r["base"], r["gst_amount"], r["payable"], r["received"], r["balance"], r["payment_status"].title()])
    t = data["totals"]["billed"]
    ws1.append(["", "", "TOTAL", t["base"], t["gst"], t["payable"], t["received"], t["balance"], ""])

    # Without Bill
    ws2 = wb.create_sheet("Without Bill (Receipts)")
    ws2.append(["Date", "Receipt No", "Client", "Project", "Mode", "Reference", "Description", "Amount"])
    _style_header(ws2, 8)
    for r in data["without_bill"]:
        ws2.append([r["date"], r["receipt_no"], r["client_name"], r["project_name"], r["mode"], r["reference"], r["description"], r["amount"]])
    ws2.append(["", "", "", "", "", "", "TOTAL", data["totals"]["without_bill"]["amount"]])

    # Payments
    ws3 = wb.create_sheet("Payments")
    ws3.append(["Date", "Source", "Project Code / Ref", "Client", "Invoice/Receipt No", "Mode", "Notes", "Amount"])
    _style_header(ws3, 8)
    for r in data["payments"]:
        ws3.append([r["date"], r.get("source", ""), r.get("project_code", ""), r.get("client_name", ""), r.get("invoice_no", ""), r.get("mode", ""), r.get("notes", ""), r["amount"]])
    ws3.append(["", "", "", "", "", "", "TOTAL", data["totals"]["payments"]["amount"]])

    # Totals
    ws4 = wb.create_sheet("Totals")
    ws4.append(["Section", "Metric", "Value"])
    _style_header(ws4, 3)
    tb = data["totals"]["billed"]
    ws4.append(["Billed", "Count", tb["count"]])
    ws4.append(["Billed", "Base", tb["base"]])
    ws4.append(["Billed", "GST", tb["gst"]])
    ws4.append(["Billed", "Payable", tb["payable"]])
    ws4.append(["Billed", "Received", tb["received"]])
    ws4.append(["Billed", "Balance", tb["balance"]])
    tw = data["totals"]["without_bill"]
    ws4.append(["Without Bill", "Count", tw["count"]])
    ws4.append(["Without Bill", "Amount", tw["amount"]])
    tp = data["totals"]["payments"]
    ws4.append(["Payments", "Count", tp["count"]])
    ws4.append(["Payments", "Total Amount", tp["amount"]])
    for k, v in tp.get("by_mode", {}).items():
        ws4.append(["Payments (by mode)", k.title(), v])
    ws4.append(["Grand Total Collected", "", data["totals"]["grand_total_collected"]])

    for ws in [ws1, ws2, ws3, ws4]:
        ws.cell(row=1, column=1).fill = section_fill if False else header_fill
        for col_idx, col in enumerate(ws.columns, 1):
            max_len = max((len(str(c.value)) for c in col if c.value is not None), default=10)
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = min(max_len + 4, 40)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fn = f"Monthly_Statement_{year:04d}_{month:02d}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fn}"'},
    )


@api_router.get("/reports/monthly-statement/pdf")
async def export_monthly_statement_pdf(month: int, year: int):
    if not (1 <= month <= 12):
        raise HTTPException(400, "Invalid month")
    data = await _build_monthly_statement(month, year)
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors as rl_colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=15*mm, rightMargin=15*mm, topMargin=12*mm, bottomMargin=12*mm)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("t", parent=styles["Title"], fontSize=16, textColor=rl_colors.HexColor("#061A11"))
    section_style = ParagraphStyle("s", parent=styles["Heading2"], fontSize=12, textColor=rl_colors.HexColor("#065F46"))
    normal = styles["Normal"]

    month_names = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    story = []
    story.append(Paragraph(f"Monthly Statement — {month_names[month]} {year}", title_style))
    story.append(Spacer(1, 6))
    story.append(Paragraph(f"Period: {data['period']['from']} to {data['period']['to']}", normal))
    story.append(Spacer(1, 10))

    def _tbl(header, rows, col_widths=None):
        data_ = [header] + rows
        t = Table(data_, colWidths=col_widths, repeatRows=1)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), rl_colors.HexColor('#061A11')),
            ('TEXTCOLOR', (0, 0), (-1, 0), rl_colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.25, rl_colors.grey),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [rl_colors.white, rl_colors.HexColor('#F0FDF4')]),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        return t

    # Billed
    story.append(Paragraph("1. Billed (Tax Invoices)", section_style))
    header = ["Date", "Invoice No", "Client", "Base", "GST", "Payable", "Received", "Balance", "Status"]
    rows = [[r["date"], r["invoice_no"], (r["client_name"] or "")[:30], f'{r["base"]:.2f}', f'{r["gst_amount"]:.2f}', f'{r["payable"]:.2f}', f'{r["received"]:.2f}', f'{r["balance"]:.2f}', r["payment_status"].title()] for r in data["billed"]]
    tb = data["totals"]["billed"]
    rows.append(["", "", "TOTAL", f'{tb["base"]:.2f}', f'{tb["gst"]:.2f}', f'{tb["payable"]:.2f}', f'{tb["received"]:.2f}', f'{tb["balance"]:.2f}', ""])
    story.append(_tbl(header, rows))
    story.append(Spacer(1, 10))

    # Without Bill
    story.append(Paragraph("2. Without Bill (Cash / Non-GST Receipts)", section_style))
    header = ["Date", "Receipt No", "Client", "Project", "Mode", "Reference", "Description", "Amount"]
    rows = [[r["date"], r["receipt_no"], (r["client_name"] or "")[:22], (r["project_name"] or "")[:20], r["mode"], (r["reference"] or "")[:15], (r["description"] or "")[:25], f'{r["amount"]:.2f}'] for r in data["without_bill"]]
    tw = data["totals"]["without_bill"]
    rows.append(["", "", "", "", "", "", "TOTAL", f'{tw["amount"]:.2f}'])
    story.append(_tbl(header, rows))
    story.append(Spacer(1, 10))

    # Payments
    story.append(Paragraph("3. Payments (Projects, Invoices & Receipts)", section_style))
    header = ["Date", "Source", "Project / Ref", "Client", "Inv/Rcp No", "Mode", "Notes", "Amount"]
    rows = [[r["date"], r.get("source", ""), (r.get("project_code") or "")[:14], (r.get("client_name") or "")[:24], r.get("invoice_no", ""), r.get("mode", ""), (r.get("notes") or "")[:30], f'{r["amount"]:.2f}'] for r in data["payments"]]
    tp = data["totals"]["payments"]
    rows.append(["", "", "", "", "", "", "TOTAL", f'{tp["amount"]:.2f}'])
    story.append(_tbl(header, rows))
    story.append(Spacer(1, 10))

    # Totals summary
    story.append(Paragraph("4. Totals Summary", section_style))
    summary_rows = [
        ["Billed - Count", str(tb["count"]), "", "Payable", f'{tb["payable"]:.2f}'],
        ["Billed - Received", f'{tb["received"]:.2f}', "", "Balance", f'{tb["balance"]:.2f}'],
        ["Without Bill - Count", str(tw["count"]), "", "Amount", f'{tw["amount"]:.2f}'],
        ["Payments - Count", str(tp["count"]), "", "Total Amount", f'{tp["amount"]:.2f}'],
        ["Grand Total Collected", "", "", "", f'{data["totals"]["grand_total_collected"]:.2f}'],
    ]
    story.append(_tbl(["Metric", "Value", "", "Metric", "Value"], summary_rows))

    doc.build(story)
    buf.seek(0)
    fn = f"Monthly_Statement_{year:04d}_{month:02d}.pdf"
    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{fn}"'},
    )


@api_router.post("/quotations/bulk-action")
async def bulk_action_quotations(payload: BulkActionPayload):
    if not payload.ids:
        return {"success": True, "count": 0}
        
    query = {"quotation_no": {"$in": payload.ids}}
    
    if payload.action == "delete":
        res = await db.quotations.delete_many(query)
        return {"success": True, "count": res.deleted_count}
        
    elif payload.action == "submit":
        res = await db.quotations.update_many(query, {"$set": {"status": "Submitted"}})
        return {"success": True, "count": res.modified_count}
        
    elif payload.action == "cancel":
        res = await db.quotations.update_many(query, {"$set": {"status": "Cancelled"}})
        return {"success": True, "count": res.modified_count}
        
    elif payload.action == "assign":
        if not payload.assignee:
            raise HTTPException(400, "Assignee required")
        res = await db.quotations.update_many(query, {"$addToSet": {"assigned_to": payload.assignee}})
        return {"success": True, "count": res.modified_count}
        
    elif payload.action == "clear_assignment":
        res = await db.quotations.update_many(query, {"$set": {"assigned_to": []}})
        return {"success": True, "count": res.modified_count}
        
    elif payload.action == "add_tags":
        if not payload.tags:
            raise HTTPException(400, "Tags required")
        res = await db.quotations.update_many(query, {"$addToSet": {"tags": {"$each": payload.tags}}})
        return {"success": True, "count": res.modified_count}
        
    raise HTTPException(400, "Invalid action")

@api_router.get("/quotations/paginated", response_model=PaginatedQuotations)
async def list_quotations_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    q_id: Optional[str] = None,
    q_title: Optional[str] = None,
    q_quotation_to: Optional[str] = None,
    q_party: Optional[str] = None,
    q_date: Optional[str] = None,
    q_order_type: Optional[str] = None,
    q_assigned_to: Optional[str] = None,
    q_created_by: Optional[str] = None,
    q_tags: Optional[str] = None,
    sortBy: Optional[str] = "created_at",
    sortDir: Optional[str] = "desc",
    status: Optional[str] = None,
    client_id: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    and_clauses = []
    if status:
        query["status"] = status
    if client_id:
        query["client_id"] = client_id
    if q:
        s = q.strip()
        and_clauses.append({"$or": [
            {"quotation_no": {"$regex": s, "$options": "i"}},
            {"id": {"$regex": s, "$options": "i"}},
            {"title": {"$regex": s, "$options": "i"}},
            {"client_name": {"$regex": s, "$options": "i"}},
            {"lead": {"$regex": s, "$options": "i"}},
            {"client_gstin": {"$regex": s, "$options": "i"}},
            {"place_of_supply": {"$regex": s, "$options": "i"}}
        ]})
        
    if filterField and filterVal and filterOp:
        # map frontend field names to db fields
        field_map = {
            "ID": "quotation_no",
            "Status": "status",
            "Customer Name": "client_name",
            "Grand Total": "grand_total"
        }
        db_field = field_map.get(filterField, filterField)
        
        # handle numeric types
        val = filterVal
        if db_field == "grand_total":
            try:
                val = float(val)
            except Exception:
                pass
                
        if filterOp == "Equals":
            query[db_field] = val
        elif filterOp == "Like":
            query[db_field] = {"$regex": str(val), "$options": "i"}
        elif filterOp == ">=":
            query[db_field] = {"$gte": val}
        elif filterOp == "<=":
            query[db_field] = {"$lte": val}

    if q_id:
        qid = q_id.strip()
        and_clauses.append({"$or": [
            {"quotation_no": {"$regex": qid, "$options": "i"}},
            {"id": {"$regex": qid, "$options": "i"}}
        ]})
    if q_title:
        qt = q_title.strip()
        and_clauses.append({"$or": [
            {"title": {"$regex": qt, "$options": "i"}},
            {"client_name": {"$regex": qt, "$options": "i"}},
            {"lead": {"$regex": qt, "$options": "i"}},
            {"subject": {"$regex": qt, "$options": "i"}},
            {"quotation_no": {"$regex": qt, "$options": "i"}}
        ]})
    if q_quotation_to:
        query["quotation_to"] = {"$regex": q_quotation_to.strip(), "$options": "i"}
    if q_party:
        p = q_party.strip()
        and_clauses.append({"$or": [
            {"client_name": {"$regex": p, "$options": "i"}},
            {"lead": {"$regex": p, "$options": "i"}},
            {"party_name": {"$regex": p, "$options": "i"}}
        ]})
    if q_date:
        d = q_date.strip().replace("/", "-")
        date_patterns = [d]
        parts = d.split("-")
        if len(parts) > 1:
            date_patterns.append("-".join(reversed(parts)))
        and_clauses.append({"$or": [
            {"transaction_date": {"$regex": pat, "$options": "i"}} for pat in set(date_patterns)
        ] + [
            {"created_at": {"$regex": pat, "$options": "i"}} for pat in set(date_patterns)
        ]})
    if q_order_type:
        query["order_type"] = {"$regex": q_order_type.strip(), "$options": "i"}
    if q_assigned_to:
        query["assigned_to"] = {"$regex": q_assigned_to.strip(), "$options": "i"}
    if q_created_by:
        cb = q_created_by.strip()
        and_clauses.append({"$or": [
            {"created_by": {"$regex": cb, "$options": "i"}},
            {"created_by_username": {"$regex": cb, "$options": "i"}}
        ]})
    if q_tags:
        query["tags"] = {"$regex": q_tags.strip(), "$options": "i"}

    if and_clauses:
        if "$and" in query:
            query["$and"].extend(and_clauses)
        else:
            query["$and"] = and_clauses

    sort_field = sortBy if sortBy else "created_at"
    sort_order = -1 if sortDir == "desc" else 1

    total = await db.quotations.count_documents(query)
    items = await db.quotations.find(query, {"_id": 0}).sort(sort_field, sort_order).skip(skip).limit(limit).to_list(limit)
    return {"data": items, "total": total}


@api_router.get("/quotations", response_model=List[Quotation])
async def get_quotations():
    docs = await db.quotations.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return docs


@api_router.get("/quotations/{quotation_id}", response_model=Quotation)
async def get_quotation(quotation_id: str):
    doc = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Quotation not found")
    return doc


@api_router.get("/quotations/{quotation_id}/neighbors")
async def get_quotation_neighbors(quotation_id: str):
    current = await db.quotations.find_one({"id": quotation_id}, {"created_at": 1})
    if not current:
        raise HTTPException(404, "Quotation not found")
        
    prev_q = await db.quotations.find({"created_at": {"$gt": current.get("created_at", "")}}).sort("created_at", 1).limit(1).to_list(1)
    next_q = await db.quotations.find({"created_at": {"$lt": current.get("created_at", "")}}).sort("created_at", -1).limit(1).to_list(1)
    
    return {
        "prev": prev_q[0]["id"] if prev_q else None,
        "next": next_q[0]["id"] if next_q else None
    }

@api_router.post("/quotations", response_model=Quotation)
async def create_quotation(data: QuotationIn, current_user: dict = Depends(auth_module.get_current_user)):
    quotation_data = data.model_dump()
    quotation_data["place_of_supply"] = format_place_of_supply(quotation_data.get("place_of_supply"), quotation_data.get("client_gstin"))
    
    if quotation_data.get("valid_till") and quotation_data.get("valid_till") < quotation_data["transaction_date"]:
        raise HTTPException(400, "Valid till date cannot be before transaction date")
        
    quotation_no = await _next_quotation_no(quotation_data.get("job_sub_type"))
    quotation_id = _new_id()
    
    doc = {
        **quotation_data,
        "id": quotation_id,
        "quotation_no": quotation_no,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    
    if _parse_bool(doc.get("is_lumpsum")):
        for itm in doc.get("items") or []:
            code = itm.get("item_code")
            amt = float(itm.get("amount") or 0)
            if code and amt > 0:
                await db.items.update_one({"item_code": code}, {"$set": {"lumpsum_amount": amt}})
                
    await db.quotations.insert_one(doc.copy())
    return doc


@api_router.put("/quotations/{quotation_id}", response_model=Quotation)
async def update_quotation(quotation_id: str, data: dict, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.quotations.find_one({"id": quotation_id})
    if not existing:
        raise HTTPException(404, "Quotation not found")
        
    quotation_data = data.copy()
    if quotation_data.get("valid_till") and quotation_data.get("transaction_date") and quotation_data.get("valid_till") < quotation_data["transaction_date"]:
        raise HTTPException(400, "Valid till date cannot be before transaction date")
        
    if "place_of_supply" in quotation_data or "client_gstin" in quotation_data:
        quotation_data["place_of_supply"] = format_place_of_supply(quotation_data.get("place_of_supply", existing.get("place_of_supply")), quotation_data.get("client_gstin", existing.get("client_gstin")))
    
    doc = {
        **existing,
        **quotation_data,
        "id": quotation_id,
        "quotation_no": existing["quotation_no"],
        "created_by_user_id": existing.get("created_by_user_id"),
        "created_by_username": existing.get("created_by_username"),
        "created_at": existing["created_at"],
        "updated_at": _now()
    }
    doc.pop("_id", None)
    
    if _parse_bool(doc.get("is_lumpsum")):
        for itm in doc.get("items") or []:
            code = itm.get("item_code")
            amt = float(itm.get("amount") or 0)
            if code and amt > 0:
                await db.items.update_one({"item_code": code}, {"$set": {"lumpsum_amount": amt}})
                
    await db.quotations.replace_one({"id": quotation_id}, doc)
    return doc


@api_router.delete("/quotations/{quotation_id}")
async def delete_quotation(quotation_id: str, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.quotations.find_one({"id": quotation_id})
    if not existing:
        raise HTTPException(404, "Quotation not found")
        
    await db.quotations.delete_one({"id": quotation_id})
    return {"status": "success", "message": "Quotation deleted successfully."}


class QuotationStatusUpdate(BaseModel):
    status: str
    order_lost_reason: Optional[str] = ""


@api_router.post("/quotations/{quotation_id}/status", response_model=Quotation)
async def update_quotation_status(quotation_id: str, payload: QuotationStatusUpdate, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.quotations.find_one({"id": quotation_id})
    if not existing:
        raise HTTPException(404, "Quotation not found")
        
    status = payload.status
    if status not in ["Draft", "Open", "Ordered", "Lost", "Cancelled", "Expired"]:
        raise HTTPException(400, "Invalid status value")
        
    update_data = {
        "status": status,
        "order_lost_reason": payload.order_lost_reason if status == "Lost" else existing.get("order_lost_reason", "")
    }
    await db.quotations.update_one({"id": quotation_id}, {"$set": update_data})
    updated = await db.quotations.find_one({"id": quotation_id}, {"_id": 0})
    return updated


# ---------------------- JOB TYPES ----------------------
@api_router.get("/job-types/paginated", response_model=PaginatedJobTypes)
async def get_job_types_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"name": {"$regex": s, "$options": "i"}}
        ]
        
    if filterField and filterVal and filterOp:
        field_map = {
            "ID": "id",
            "Job Type Name": "name"
        }
        db_field = field_map.get(filterField, filterField)
        
        val = filterVal
        if filterOp == "Equals":
            query[db_field] = val
        elif filterOp == "Like":
            query[db_field] = {"$regex": str(val), "$options": "i"}

    total = await db.job_types.count_documents(query)
    items = await db.job_types.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit).to_list(limit)
    return {"data": items, "total": total}

@api_router.get("/job-types", response_model=List[JobType])
async def get_job_types():
    docs = await db.job_types.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return docs

@api_router.get("/job-types/{id}", response_model=JobType)
async def get_job_type(id: str):
    doc = await db.job_types.find_one({"id": id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Job Type not found")
    return doc

@api_router.post("/job-types", response_model=JobType)
async def create_job_type(data: JobTypeIn, current_user: dict = Depends(auth_module.get_current_user)):
    job_type_id = _new_id()
    doc = {
        **data.model_dump(),
        "id": job_type_id,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.job_types.insert_one(doc.copy())
    return doc

@api_router.put("/job-types/{id}", response_model=JobType)
async def update_job_type(id: str, data: JobTypeIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.job_types.find_one({"id": id})
    if not existing:
        raise HTTPException(404, "Job Type not found")
    
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.job_types.update_one({"id": id}, {"$set": update_data})
    return await db.job_types.find_one({"id": id}, {"_id": 0})

@api_router.delete("/job-types/{id}")
async def delete_job_type(id: str):
    result = await db.job_types.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Job Type not found")
    return {"message": "Deleted successfully"}

# ---------------------- JOB SUB TYPES ----------------------
@api_router.get("/job-sub-types/paginated", response_model=PaginatedJobSubTypes)
async def get_job_sub_types_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"name": {"$regex": s, "$options": "i"}},
            {"parent_job_type_name": {"$regex": s, "$options": "i"}}
        ]
        
    if filterField and filterVal and filterOp:
        field_map = {
            "ID": "id",
            "Job Sub Type Name": "name",
            "Parent Job Type Name": "parent_job_type_name"
        }
        db_field = field_map.get(filterField, filterField)
        
        val = filterVal
        if filterOp == "Equals":
            query[db_field] = val
        elif filterOp == "Like":
            query[db_field] = {"$regex": str(val), "$options": "i"}

    total = await db.job_sub_types.count_documents(query)
    items = await db.job_sub_types.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit).to_list(limit)
    return {"data": items, "total": total}

@api_router.get("/job-sub-types", response_model=List[JobSubType])
async def get_job_sub_types():
    docs = await db.job_sub_types.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return docs

@api_router.get("/job-sub-types/{id}", response_model=JobSubType)
async def get_job_sub_type(id: str):
    doc = await db.job_sub_types.find_one({"id": id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Job Sub Type not found")
    return doc

@api_router.post("/job-sub-types", response_model=JobSubType)
async def create_job_sub_type(data: JobSubTypeIn, current_user: dict = Depends(auth_module.get_current_user)):
    job_sub_type_id = _new_id()
    doc = {
        **data.model_dump(),
        "id": job_sub_type_id,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.job_sub_types.insert_one(doc.copy())
    return doc

@api_router.put("/job-sub-types/{id}", response_model=JobSubType)
async def update_job_sub_type(id: str, data: JobSubTypeIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.job_sub_types.find_one({"id": id})
    if not existing:
        raise HTTPException(404, "Job Sub Type not found")
        
    if existing.get("image") and data.image != existing.get("image"):
        try:
            old_val = existing["image"]
            if old_val.startswith("/api/uploads/"):
                old_fname = old_val.rsplit("/", 1)[-1]
                for sub in ["job-sub-types", "general", "item-images", "test-images", "auditjobs"]:
                    old_fp = ROOT_DIR / "uploads" / sub / old_fname
                    if old_fp.exists():
                        old_fp.unlink()
                        break
        except Exception:
            pass
    
    
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.job_sub_types.update_one({"id": id}, {"$set": update_data})
    return await db.job_sub_types.find_one({"id": id}, {"_id": 0})

@api_router.delete("/job-sub-types/{id}")
async def delete_job_sub_type(id: str):
    result = await db.job_sub_types.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Job Sub Type not found")
    return {"message": "Deleted successfully"}

# ---------------------- TAX CATEGORIES ----------------------
@api_router.get("/tax-categories/paginated", response_model=PaginatedTaxCategories)
async def get_tax_categories_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"title": {"$regex": s, "$options": "i"}}
        ]
    if filterField and filterOp and filterVal:
        if filterOp == "eq": query[filterField] = filterVal
        elif filterOp == "neq": query[filterField] = {"$ne": filterVal}
        elif filterOp == "like": query[filterField] = {"$regex": filterVal, "$options": "i"}

    total = await db.tax_categories.count_documents(query)
    cursor = db.tax_categories.find(query).sort("created_at", -1).skip(skip).limit(limit)
    data = [TaxCategory(**doc) async for doc in cursor]
    return PaginatedTaxCategories(data=data, total=total)

@api_router.get("/tax-categories", response_model=List[TaxCategory])
async def get_all_tax_categories():
    cursor = db.tax_categories.find({}).sort("title", 1)
    return [TaxCategory(**doc) async for doc in cursor]

@api_router.get("/tax-categories/{id}", response_model=TaxCategory)
async def get_tax_category(id: str):
    doc = await db.tax_categories.find_one({"id": id})
    if not doc: raise HTTPException(404, "Tax Category not found")
    return TaxCategory(**doc)

@api_router.post("/tax-categories", response_model=TaxCategory)
async def create_tax_category(data: TaxCategoryIn, current_user: dict = Depends(auth_module.get_current_user)):
    cat_id = data.title.strip().replace(" ", "-").lower() + "-" + str(int(time.time()))[:6]
    doc = {
        **data.model_dump(),
        "id": cat_id,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.tax_categories.insert_one(doc.copy())
    return doc

@api_router.put("/tax-categories/{id}", response_model=TaxCategory)
async def update_tax_category(id: str, data: TaxCategoryIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.tax_categories.find_one({"id": id})
    if not existing: raise HTTPException(404, "Tax Category not found")
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.tax_categories.update_one({"id": id}, {"$set": update_data})
    return await db.tax_categories.find_one({"id": id}, {"_id": 0})

@api_router.delete("/tax-categories/{id}")
async def delete_tax_category(id: str):
    result = await db.tax_categories.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Tax Category not found")
    return {"message": "Deleted successfully"}

# ---------------------- SALES TAX TEMPLATES ----------------------
@api_router.get("/sales-tax-templates/paginated", response_model=PaginatedSalesTaxTemplates)
async def get_sales_tax_templates_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"title": {"$regex": s, "$options": "i"}}
        ]
    if filterField and filterOp and filterVal:
        if filterOp == "eq": query[filterField] = filterVal
        elif filterOp == "neq": query[filterField] = {"$ne": filterVal}
        elif filterOp == "like": query[filterField] = {"$regex": filterVal, "$options": "i"}

    total = await db.sales_tax_templates.count_documents(query)
    cursor = db.sales_tax_templates.find(query).sort("created_at", -1).skip(skip).limit(limit)
    data = [SalesTaxTemplate(**doc) async for doc in cursor]
    return PaginatedSalesTaxTemplates(data=data, total=total)

@api_router.get("/sales-tax-templates", response_model=List[SalesTaxTemplate])
async def get_all_sales_tax_templates():
    cursor = db.sales_tax_templates.find({}).sort("title", 1)
    return [SalesTaxTemplate(**doc) async for doc in cursor]

@api_router.get("/sales-tax-templates/{id}", response_model=SalesTaxTemplate)
async def get_sales_tax_template(id: str):
    doc = await db.sales_tax_templates.find_one({"id": id})
    if not doc: raise HTTPException(404, "Sales Tax Template not found")
    return SalesTaxTemplate(**doc)

@api_router.post("/sales-tax-templates", response_model=SalesTaxTemplate)
async def create_sales_tax_template(data: SalesTaxTemplateIn, current_user: dict = Depends(auth_module.get_current_user)):
    tpl_id = data.title.strip().replace(" ", "-").lower() + "-" + str(int(time.time()))[:6]
    doc = {
        **data.model_dump(),
        "id": tpl_id,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.sales_tax_templates.insert_one(doc.copy())
    return doc

@api_router.put("/sales-tax-templates/{id}", response_model=SalesTaxTemplate)
async def update_sales_tax_template(id: str, data: SalesTaxTemplateIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.sales_tax_templates.find_one({"id": id})
    if not existing: raise HTTPException(404, "Sales Tax Template not found")
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.sales_tax_templates.update_one({"id": id}, {"$set": update_data})
    return await db.sales_tax_templates.find_one({"id": id}, {"_id": 0})

@api_router.delete("/sales-tax-templates/{id}")
async def delete_sales_tax_template(id: str):
    result = await db.sales_tax_templates.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Sales Tax Template not found")
    return {"message": "Deleted successfully"}


# ---------------------- PAYMENT TERMS MASTER ----------------------
@api_router.get("/payment-terms/paginated", response_model=PaginatedPaymentTerms)
async def get_payment_terms_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"payment_term_name": {"$regex": s, "$options": "i"}},
            {"description": {"$regex": s, "$options": "i"}}
        ]
    if filterField and filterOp and filterVal:
        if filterOp == "eq": query[filterField] = filterVal
        elif filterOp == "neq": query[filterField] = {"$ne": filterVal}
        elif filterOp == "like": query[filterField] = {"$regex": filterVal, "$options": "i"}

    total = await db.payment_terms.count_documents(query)
    cursor = db.payment_terms.find(query).sort("created_at", -1).skip(skip).limit(limit)
    data = [PaymentTermMaster(**doc) async for doc in cursor]
    return PaginatedPaymentTerms(data=data, total=total)

@api_router.get("/payment-terms", response_model=List[PaymentTermMaster])
async def get_all_payment_terms():
    cursor = db.payment_terms.find({}).sort("payment_term_name", 1)
    return [PaymentTermMaster(**doc) async for doc in cursor]

@api_router.get("/payment-terms/{id}", response_model=PaymentTermMaster)
async def get_payment_term(id: str):
    doc = await db.payment_terms.find_one({"id": id})
    if not doc: raise HTTPException(404, "Payment Term not found")
    return PaymentTermMaster(**doc)

@api_router.post("/payment-terms", response_model=PaymentTermMaster)
async def create_payment_term(data: PaymentTermIn, current_user: dict = Depends(auth_module.get_current_user)):
    pt_name = (data.payment_term_name or data.payment_term or "").strip()
    if not pt_name:
        raise HTTPException(400, "Payment Term Name is required")
    pt_id = pt_name.replace(" ", "-").lower() + "-" + str(int(time.time()))[:6]
    doc = {
        **data.model_dump(),
        "id": pt_id,
        "payment_term_name": pt_name,
        "payment_term": pt_name,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.payment_terms.insert_one(doc.copy())
    return doc

@api_router.put("/payment-terms/{id}", response_model=PaymentTermMaster)
async def update_payment_term(id: str, data: PaymentTermIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.payment_terms.find_one({"id": id})
    if not existing: raise HTTPException(404, "Payment Term not found")
    pt_name = (data.payment_term_name or data.payment_term or "").strip()
    if not pt_name:
        pt_name = existing.get("payment_term_name") or existing.get("payment_term") or id
    update_data = {
        **data.model_dump(),
        "payment_term_name": pt_name,
        "payment_term": pt_name,
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.payment_terms.update_one({"id": id}, {"$set": update_data})
    return await db.payment_terms.find_one({"id": id}, {"_id": 0})

@api_router.delete("/payment-terms/{id}")
async def delete_payment_term(id: str):
    result = await db.payment_terms.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Payment Term not found")
    return {"message": "Deleted successfully"}


# ---------------------- PAYMENT TERMS TEMPLATES ----------------------
@api_router.get("/payment-terms-templates/paginated", response_model=PaginatedPaymentTermsTemplates)
async def get_payment_terms_templates_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"template_name": {"$regex": s, "$options": "i"}}
        ]
    if filterField and filterOp and filterVal:
        if filterOp == "eq": query[filterField] = filterVal
        elif filterOp == "neq": query[filterField] = {"$ne": filterVal}
        elif filterOp == "like": query[filterField] = {"$regex": filterVal, "$options": "i"}

    total = await db.payment_terms_templates.count_documents(query)
    cursor = db.payment_terms_templates.find(query).sort("created_at", -1).skip(skip).limit(limit)
    data = [PaymentTermsTemplate(**doc) async for doc in cursor]
    return PaginatedPaymentTermsTemplates(data=data, total=total)

@api_router.get("/payment-terms-templates", response_model=List[PaymentTermsTemplate])
async def get_all_payment_terms_templates():
    cursor = db.payment_terms_templates.find({}).sort("template_name", 1)
    return [PaymentTermsTemplate(**doc) async for doc in cursor]

@api_router.get("/payment-terms-templates/{id}", response_model=PaymentTermsTemplate)
async def get_payment_terms_template(id: str):
    doc = await db.payment_terms_templates.find_one({"id": id})
    if not doc: raise HTTPException(404, "Payment Terms Template not found")
    return PaymentTermsTemplate(**doc)

@api_router.post("/payment-terms-templates", response_model=PaymentTermsTemplate)
async def create_payment_terms_template(data: PaymentTermsTemplateIn, current_user: dict = Depends(auth_module.get_current_user)):
    tpl_id = data.template_name.strip().replace(" ", "-").lower() + "-" + str(int(time.time()))[:6]
    doc = {
        **data.model_dump(),
        "id": tpl_id,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.payment_terms_templates.insert_one(doc.copy())
    return doc

@api_router.put("/payment-terms-templates/{id}", response_model=PaymentTermsTemplate)
async def update_payment_terms_template(id: str, data: PaymentTermsTemplateIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.payment_terms_templates.find_one({"id": id})
    if not existing: raise HTTPException(404, "Payment Terms Template not found")
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.payment_terms_templates.update_one({"id": id}, {"$set": update_data})
    return await db.payment_terms_templates.find_one({"id": id}, {"_id": 0})

@api_router.delete("/payment-terms-templates/{id}")
async def delete_payment_terms_template(id: str):
    result = await db.payment_terms_templates.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Payment Terms Template not found")
    return {"message": "Deleted successfully"}


# ---------------------- TERMS AND CONDITIONS ----------------------
@api_router.get("/terms-and-conditions/paginated", response_model=PaginatedTermsAndConditions)
async def get_terms_and_conditions_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"title": {"$regex": s, "$options": "i"}}
        ]
    
    if filterField and filterOp and filterVal:
        if filterOp == "=":
            query[filterField] = filterVal
        elif filterOp == "like":
            query[filterField] = {"$regex": filterVal, "$options": "i"}

    cursor = db.terms_and_conditions.find(query).sort("created_at", -1).skip(skip).limit(limit)
    data = await cursor.to_list(length=limit)
    total = await db.terms_and_conditions.count_documents(query)
    for doc in data:
        doc.pop("_id", None)
    return {"data": data, "total": total}

@api_router.get("/terms-and-conditions", response_model=List[TermsAndConditions])
async def get_all_terms_and_conditions():
    cursor = db.terms_and_conditions.find({}).sort("title", 1)
    data = await cursor.to_list(length=1000)
    for doc in data:
        doc.pop("_id", None)
    return data

@api_router.get("/terms-and-conditions/{id}", response_model=TermsAndConditions)
async def get_terms_and_conditions(id: str):
    doc = await db.terms_and_conditions.find_one({"id": id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Terms and Conditions not found")
    return doc

@api_router.post("/terms-and-conditions", response_model=TermsAndConditions)
async def create_terms_and_conditions(data: TermsAndConditionsIn, current_user: dict = Depends(auth_module.get_current_user)):
    new_doc = {
        **data.model_dump(),
        "id": data.title,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.terms_and_conditions.insert_one(new_doc.copy())
    return new_doc

@api_router.put("/terms-and-conditions/{id}", response_model=TermsAndConditions)
async def update_terms_and_conditions(id: str, data: TermsAndConditionsIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.terms_and_conditions.find_one({"id": id})
    if not existing: raise HTTPException(404, "Terms and Conditions not found")
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.terms_and_conditions.update_one({"id": id}, {"$set": update_data})
    return await db.terms_and_conditions.find_one({"id": id}, {"_id": 0})

@api_router.delete("/terms-and-conditions/{id}")
async def delete_terms_and_conditions(id: str):
    result = await db.terms_and_conditions.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Terms and Conditions not found")
    return {"message": "Deleted successfully"}


# ---------------------- LETTER HEADS ----------------------
@api_router.get("/letter-heads/paginated", response_model=PaginatedLetterHeads)
async def get_paginated_letter_heads(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: Optional[str] = None
):
    query = {}
    if search:
        query = {"name": {"$regex": search, "$options": "i"}}
    
    total = await db.letter_heads.count_documents(query)
    skip = (page - 1) * limit
    cursor = db.letter_heads.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit)
    data = await cursor.to_list(length=limit)
    return {"data": data, "total": total}

@api_router.get("/letter-heads", response_model=List[LetterHead])
async def get_letter_heads():
    cursor = db.letter_heads.find({}, {"_id": 0}).sort("created_at", -1)
    return await cursor.to_list(length=None)

@api_router.get("/letter-heads/{id}", response_model=LetterHead)
async def get_letter_head(id: str):
    lh = await db.letter_heads.find_one({"id": id}, {"_id": 0})
    if not lh: raise HTTPException(404, "Letter Head not found")
    return lh

@api_router.post("/letter-heads", response_model=LetterHead)
async def create_letter_head(data: LetterHeadIn, current_user: dict = Depends(auth_module.get_current_user)):
    new_lh = {
        **data.model_dump(),
        "id": _new_id(),
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.letter_heads.insert_one(new_lh)
    return await db.letter_heads.find_one({"id": new_lh["id"]}, {"_id": 0})

@api_router.put("/letter-heads/{id}", response_model=LetterHead)
async def update_letter_head(id: str, data: LetterHeadIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.letter_heads.find_one({"id": id})
    if not existing: raise HTTPException(404, "Letter Head not found")
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.letter_heads.update_one({"id": id}, {"$set": update_data})
    return await db.letter_heads.find_one({"id": id}, {"_id": 0})

@api_router.delete("/letter-heads/{id}")
async def delete_letter_head(id: str):
    result = await db.letter_heads.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Letter Head not found")
    return {"message": "Deleted successfully"}


# ---------------------- PRINT HEADINGS ----------------------
@api_router.get("/print-headings/paginated", response_model=PaginatedPrintHeadings)
async def get_paginated_print_headings(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    search: Optional[str] = None
):
    query = {}
    if search:
        query = {"print_heading": {"$regex": search, "$options": "i"}}
    
    total = await db.print_headings.count_documents(query)
    skip = (page - 1) * limit
    cursor = db.print_headings.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit)
    data = await cursor.to_list(length=limit)
    return {"data": data, "total": total}

@api_router.get("/print-headings", response_model=List[PrintHeading])
async def get_print_headings():
    cursor = db.print_headings.find({}, {"_id": 0}).sort("created_at", -1)
    return await cursor.to_list(length=None)

@api_router.get("/print-headings/{id}", response_model=PrintHeading)
async def get_print_heading(id: str):
    ph = await db.print_headings.find_one({"id": id}, {"_id": 0})
    if not ph: raise HTTPException(404, "Print Heading not found")
    return ph

@api_router.post("/print-headings", response_model=PrintHeading)
async def create_print_heading(data: PrintHeadingIn, current_user: dict = Depends(auth_module.get_current_user)):
    new_ph = {
        **data.model_dump(),
        "id": _new_id(),
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.print_headings.insert_one(new_ph)
    return await db.print_headings.find_one({"id": new_ph["id"]}, {"_id": 0})

@api_router.put("/print-headings/{id}", response_model=PrintHeading)
async def update_print_heading(id: str, data: PrintHeadingIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.print_headings.find_one({"id": id})
    if not existing: raise HTTPException(404, "Print Heading not found")
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.print_headings.update_one({"id": id}, {"$set": update_data})
    return await db.print_headings.find_one({"id": id}, {"_id": 0})

@api_router.delete("/print-headings/{id}")
async def delete_print_heading(id: str):
    result = await db.print_headings.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Print Heading not found")
    return {"message": "Deleted successfully"}


# ---------------------- OPPORTUNITIES ----------------------
@api_router.get("/opportunity-types", response_model=List[OpportunityType])
async def get_opportunity_types():
    cursor = db.opportunity_types.find({}, {"_id": 0})
    return await cursor.to_list(length=None)

@api_router.post("/opportunity-types", response_model=OpportunityType)
async def create_opportunity_type(data: OpportunityTypeIn):
    new_type = {**data.model_dump(), "id": _new_id()}
    await db.opportunity_types.insert_one(new_type)
    return await db.opportunity_types.find_one({"id": new_type["id"]}, {"_id": 0})

@api_router.delete("/opportunity-types/{id}")
async def delete_opportunity_type(id: str):
    result = await db.opportunity_types.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Opportunity Type not found")
    return {"message": "Deleted successfully"}

@api_router.get("/opportunities", response_model=List[Opportunity])
async def get_opportunities():
    cursor = db.opportunities.find({}, {"_id": 0}).sort("created_at", -1)
    return await cursor.to_list(length=None)

@api_router.post("/opportunities", response_model=Opportunity)
async def create_opportunity(data: OpportunityIn):
    new_opp = {
        **data.model_dump(),
        "id": _new_id(),
        "created_at": _now()
    }
    await db.opportunities.insert_one(new_opp)
    return await db.opportunities.find_one({"id": new_opp["id"]}, {"_id": 0})

# ---------------------- LEADS ----------------------
@api_router.get("/leads/paginated", response_model=PaginatedLeads)
async def get_leads_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"lead_name": {"$regex": s, "$options": "i"}},
            {"company_name": {"$regex": s, "$options": "i"}},
            {"name": {"$regex": s, "$options": "i"}}
        ]
    total = await db.leads.count_documents(query)
    cursor = db.leads.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit)
    data = await cursor.to_list(length=limit)
    return PaginatedLeads(data=data, total=total)

@api_router.get("/leads", response_model=List[Lead])
async def get_leads():
    cursor = db.leads.find({}, {"_id": 0}).sort("created_at", -1)
    return await cursor.to_list(length=None)

@api_router.get("/leads/{id}", response_model=Lead)
async def get_lead(id: str):
    t = await db.leads.find_one({"id": id}, {"_id": 0})
    if not t: raise HTTPException(404, "Lead not found")
    return t

@api_router.post("/leads", response_model=Lead)
async def create_lead(data: LeadIn, current_user: dict = Depends(auth_module.get_current_user)):
    lead_dict = data.model_dump()
    if not lead_dict.get("name"):
        lead_dict["name"] = lead_dict.get("lead_name", "")
    new_t = {
        **lead_dict,
        "id": _new_id(),
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.leads.insert_one(new_t)
    return await db.leads.find_one({"id": new_t["id"]}, {"_id": 0})

@api_router.put("/leads/{id}", response_model=Lead)
async def update_lead(id: str, data: LeadIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.leads.find_one({"id": id})
    if not existing: raise HTTPException(404, "Lead not found")
    lead_dict = data.model_dump()
    if not lead_dict.get("name"):
        lead_dict["name"] = lead_dict.get("lead_name", existing.get("lead_name", ""))
    update_data = {
        **lead_dict,
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.leads.update_one({"id": id}, {"$set": update_data})
    return await db.leads.find_one({"id": id}, {"_id": 0})

@api_router.delete("/leads/{id}")
async def delete_lead(id: str):
    result = await db.leads.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Lead not found")
    return {"message": "Deleted successfully"}


# ---------------------- SCOPE OF WORK ----------------------
@api_router.get("/scope-of-works/paginated", response_model=PaginatedScopeOfWorks)
async def get_scope_of_works_paginated(
    page: int = 1,
    limit: int = 25,
    q: Optional[str] = None,
    filterField: Optional[str] = None,
    filterOp: Optional[str] = None,
    filterVal: Optional[str] = None
):
    skip = (page - 1) * limit
    query = {}
    if q:
        s = q.strip()
        query["$or"] = [
            {"id": {"$regex": s, "$options": "i"}},
            {"job_type_name": {"$regex": s, "$options": "i"}},
            {"job_sub_type_name": {"$regex": s, "$options": "i"}},
            {"name": {"$regex": s, "$options": "i"}}
        ]
        
    if filterField and filterVal and filterOp:
        field_map = {
            "ID": "name",
            "Job Type": "job_type_name",
            "Job Sub Type": "job_sub_type_name"
        }
        db_field = field_map.get(filterField, filterField)
        
        val = filterVal
        if filterOp == "Equals":
            query[db_field] = val
        elif filterOp == "Like":
            query[db_field] = {"$regex": str(val), "$options": "i"}

    total = await db.scope_of_works.count_documents(query)
    items = await db.scope_of_works.find(query, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit).to_list(limit)
    return {"data": items, "total": total}

@api_router.get("/scope-of-works", response_model=List[ScopeOfWork])
async def get_scope_of_works():
    docs = await db.scope_of_works.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return docs

@api_router.get("/scope-of-works/{id}", response_model=ScopeOfWork)
async def get_scope_of_work(id: str):
    doc = await db.scope_of_works.find_one({"id": id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Scope of Work not found")
    return doc

# ------------------- ITEMS -------------------

@api_router.get("/items", response_model=List[Item])
async def get_items():
    cursor = db.items.find({}).sort("created_at", -1)
    return [Item(**doc) async for doc in cursor]

@api_router.post("/items", response_model=Item)
async def create_item(data: ItemIn, current_user=Depends(auth_module.get_current_user)):
    existing = await db.items.find_one({"item_code": data.item_code})
    if existing:
        raise HTTPException(400, "Item with this code already exists")
    
    doc = data.model_dump()
    doc["id"] = secrets.token_hex(12)
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    doc["created_by_user_id"] = current_user.get("id")
    doc["created_by_username"] = current_user.get("username")
    
    await db.items.insert_one(doc)
    return Item(**doc)

@api_router.get("/items/paginated", response_model=PaginatedItems)
async def get_items_paginated(
    page: int = 1,
    limit: int = 25,
    q: str = "",
    filterField: str = "",
    filterOp: str = "",
    filterVal: str = "",
):
    query = {}
    if q:
        query["$or"] = [
            {"item_code": {"$regex": q, "$options": "i"}},
            {"item_name": {"$regex": q, "$options": "i"}},
            {"item_group": {"$regex": q, "$options": "i"}}
        ]
    
    if filterField and filterVal:
        if filterOp == "Equals":
            query[filterField] = filterVal
        elif filterOp == "Like":
            query[filterField] = {"$regex": filterVal, "$options": "i"}

    skip = (page - 1) * limit
    cursor = db.items.find(query).sort("created_at", -1).skip(skip).limit(limit)
    docs = await cursor.to_list(limit)
    total = await db.items.count_documents(query)
    
    return {"data": [Item(**d) for d in docs], "total": total}

@api_router.get("/items/{id}", response_model=Item)
async def get_item(id: str):
    doc = await db.items.find_one({"id": id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Item not found")
    return doc

@api_router.put("/items/{id}", response_model=Item)
async def update_item(id: str, data: ItemIn, current_user=Depends(auth_module.get_current_user)):
    existing = await db.items.find_one({"id": id})
    if not existing:
        raise HTTPException(404, "Item not found")
        
    doc = existing.copy()
    doc.update(data.model_dump())
    doc["last_edited_by_user_id"] = current_user.get("id")
    doc["last_edited_by_username"] = current_user.get("username")
    doc["last_edited_at"] = datetime.now(timezone.utc).isoformat()
    
    await db.items.replace_one({"id": id}, doc)
    return Item(**doc)

@api_router.delete("/items/{id}")
async def delete_item(id: str, current_user=Depends(auth_module.get_current_user)):
    res = await db.items.delete_one({"id": id})
    if res.deleted_count == 0:
        raise HTTPException(404, "Item not found")
    return {"ok": True}

# ------------------- SCOPE OF WORKS -------------------

@api_router.post("/scope-of-works", response_model=ScopeOfWork)
async def create_scope_of_work(data: ScopeOfWorkIn, current_user: dict = Depends(auth_module.get_current_user)):
    sow_id = _new_id()
    name = f"{data.job_type_name}-{data.job_sub_type_name}" if data.job_sub_type_name else data.job_type_name
    doc = {
        **data.model_dump(),
        "id": sow_id,
        "name": name,
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "created_at": _now()
    }
    await db.scope_of_works.insert_one(doc.copy())
    return doc

@api_router.put("/scope-of-works/{id}", response_model=ScopeOfWork)
async def update_scope_of_work(id: str, data: ScopeOfWorkIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.scope_of_works.find_one({"id": id})
    if not existing:
        raise HTTPException(404, "Scope of Work not found")
    
    name = f"{data.job_type_name}-{data.job_sub_type_name}" if data.job_sub_type_name else data.job_type_name
    update_data = {
        **data.model_dump(),
        "name": name,
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.scope_of_works.update_one({"id": id}, {"$set": update_data})
    return await db.scope_of_works.find_one({"id": id}, {"_id": 0})

@api_router.delete("/scope-of-works/{id}")
async def delete_scope_of_work(id: str):
    result = await db.scope_of_works.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Scope of Work not found")
    return {"message": "Deleted successfully"}
# --- ADDRESS ENDPOINTS ---

@api_router.get("/addresses", response_model=PaginatedAddresses)
async def get_addresses(
    page: int = 1, 
    limit: int = 50, 
    search: str = "",
    link_document_type: str = "",
    link_name: str = "",
    address_type: str = "",
    filterField: str = "",
    filterOp: str = "",
    filterVal: str = "",
    current_user: dict = Depends(auth_module.get_current_user)
):
    skip = (page - 1) * limit
    query = {}
    if search:
        query["$or"] = [
            {"address_line1": {"$regex": search, "$options": "i"}},
            {"city": {"$regex": search, "$options": "i"}},
            {"link_name": {"$regex": search, "$options": "i"}}
        ]
    if link_document_type:
        query["link_document_type"] = link_document_type
    if link_name:
        query["link_name"] = link_name
    if address_type:
        query["address_type"] = address_type
        
    if filterField and filterOp and filterVal:
        db_field = filterField.lower().replace(" ", "_")
        if filterField == "Address Type":
            db_field = "address_type"
        elif filterField == "ID":
            db_field = "id"
        elif filterField == "City/Town":
            db_field = "city"
            
        if filterOp == "Equals":
            query[db_field] = filterVal
        elif filterOp == "Like":
            query[db_field] = {"$regex": filterVal, "$options": "i"}
        elif filterOp == ">=":
            query[db_field] = {"$gte": filterVal}
        elif filterOp == "<=":
            query[db_field] = {"$lte": filterVal}
        
    cursor = db.addresses.find(query).sort("created_at", -1).skip(skip).limit(limit)
    addresses = await cursor.to_list(length=limit)
    total = await db.addresses.count_documents(query)
    return PaginatedAddresses(data=addresses, total=total)

@api_router.post("/addresses", response_model=Address)
async def create_address(data: AddressIn, current_user: dict = Depends(auth_module.get_current_user)):
    new_id = f"ADDR-{uuid.uuid4().hex[:8].upper()}"
    address_doc = {
        **data.model_dump(),
        "id": new_id,
        "created_at": _now(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.addresses.insert_one(address_doc)
    return await db.addresses.find_one({"id": new_id}, {"_id": 0})

@api_router.get("/addresses/{id}", response_model=Address)
async def get_address(id: str, current_user: dict = Depends(auth_module.get_current_user)):
    doc = await db.addresses.find_one({"id": id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Address not found")
    return doc

@api_router.put("/addresses/{id}", response_model=Address)
async def update_address(id: str, data: AddressIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.addresses.find_one({"id": id})
    if not existing:
        raise HTTPException(404, "Address not found")
    
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.addresses.update_one({"id": id}, {"$set": update_data})
    return await db.addresses.find_one({"id": id}, {"_id": 0})

@api_router.delete("/addresses/{id}")
async def delete_address(id: str):
    result = await db.addresses.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Address not found")
    return {"message": "Deleted successfully"}


# --- SITE ADDRESS ENDPOINTS ---

@api_router.get("/site-addresses", response_model=PaginatedSiteAddresses)
async def get_site_addresses(
    page: int = 1,
    limit: int = 50,
    search: str = "",
    current_user: dict = Depends(auth_module.get_current_user)
):
    skip = (page - 1) * limit
    query = {}
    if search:
        import re
        s = re.escape(search)
        query = {"$or": [
            {"title": {"$regex": s, "$options": "i"}},
            {"address_line1": {"$regex": s, "$options": "i"}},
            {"city": {"$regex": s, "$options": "i"}}
        ]}

    cursor = db.site_addresses.find(query).sort("created_at", -1).skip(skip).limit(limit)
    addresses = await cursor.to_list(length=limit)
    total = await db.site_addresses.count_documents(query)
    return PaginatedSiteAddresses(data=addresses, total=total)

@api_router.post("/site-addresses", response_model=SiteAddress)
async def create_site_address(data: SiteAddressIn, current_user: dict = Depends(auth_module.get_current_user)):
    new_id = f"SADDR-{uuid.uuid4().hex[:8].upper()}"
    address_doc = {
        **data.model_dump(),
        "id": new_id,
        "created_at": _now(),
        "created_by_user_id": current_user.get("id"),
        "created_by_username": current_user.get("username"),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.site_addresses.insert_one(address_doc)
    return await db.site_addresses.find_one({"id": new_id}, {"_id": 0})

@api_router.get("/site-addresses/{id}", response_model=SiteAddress)
async def get_site_address(id: str, current_user: dict = Depends(auth_module.get_current_user)):
    doc = await db.site_addresses.find_one({"id": id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Site Address not found")
    return doc

@api_router.put("/site-addresses/{id}", response_model=SiteAddress)
async def update_site_address(id: str, data: SiteAddressIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.site_addresses.find_one({"id": id})
    if not existing:
        raise HTTPException(404, "Site Address not found")
    
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.site_addresses.update_one({"id": id}, {"$set": update_data})
    return await db.site_addresses.find_one({"id": id}, {"_id": 0})

@api_router.delete("/site-addresses/{id}")
async def delete_site_address(id: str):
    result = await db.site_addresses.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Site Address not found")
    return {"message": "Deleted successfully"}


# --- CONTACT ENDPOINTS ---

@api_router.get("/contacts", response_model=PaginatedContacts)
async def get_contacts(
    page: int = 1, 
    limit: int = 50, 
    search: str = "",
    link_document_type: str = "",
    link_name: str = "",
    filterField: str = "",
    filterOp: str = "",
    filterVal: str = "",
    current_user: dict = Depends(auth_module.get_current_user)
):
    skip = (page - 1) * limit
    query = {}
    if search:
        query["$or"] = [
            {"first_name": {"$regex": search, "$options": "i"}},
            {"last_name": {"$regex": search, "$options": "i"}},
            {"emails.email_id": {"$regex": search, "$options": "i"}},
            {"numbers.number": {"$regex": search, "$options": "i"}},
            {"company_name": {"$regex": search, "$options": "i"}}
        ]
        
    if link_document_type or link_name:
        link_query = {}
        if link_document_type:
            link_query["link_document_type"] = link_document_type
        if link_name:
            link_query["link_name"] = link_name
        query["links"] = {"$elemMatch": link_query}
        
    if filterField and filterOp and filterVal:
        db_field = filterField.lower().replace(" ", "_")
        if filterField == "ID":
            db_field = "id"
        elif filterField == "Full Name":
            db_field = "first_name" # rough approximation
            
        if filterOp == "Equals":
            query[db_field] = filterVal
        elif filterOp == "Like":
            query[db_field] = {"$regex": filterVal, "$options": "i"}
        elif filterOp == ">=":
            query[db_field] = {"$gte": filterVal}
        elif filterOp == "<=":
            query[db_field] = {"$lte": filterVal}
        
    cursor = db.contacts.find(query).sort("created_at", -1).skip(skip).limit(limit)
    contacts = await cursor.to_list(length=limit)
    total = await db.contacts.count_documents(query)
    return PaginatedContacts(data=contacts, total=total)

@api_router.post("/contacts", response_model=Contact)
async def create_contact(data: ContactIn, current_user: dict = Depends(auth_module.get_current_user)):
    new_id = f"CONT-{uuid.uuid4().hex[:8].upper()}"
    contact_doc = {
        **data.model_dump(),
        "id": new_id,
        "created_at": _now(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.contacts.insert_one(contact_doc)
    return await db.contacts.find_one({"id": new_id}, {"_id": 0})

@api_router.get("/contacts/{id}", response_model=Contact)
async def get_contact(id: str, current_user: dict = Depends(auth_module.get_current_user)):
    doc = await db.contacts.find_one({"id": id}, {"_id": 0})
    if not doc:
        raise HTTPException(404, "Contact not found")
    return doc

@api_router.put("/contacts/{id}", response_model=Contact)
async def update_contact(id: str, data: ContactIn, current_user: dict = Depends(auth_module.get_current_user)):
    existing = await db.contacts.find_one({"id": id})
    if not existing:
        raise HTTPException(404, "Contact not found")
    
    update_data = {
        **data.model_dump(),
        "last_edited_by_user_id": current_user.get("id"),
        "last_edited_by_username": current_user.get("username"),
        "last_edited_at": _now()
    }
    await db.contacts.update_one({"id": id}, {"$set": update_data})
    return await db.contacts.find_one({"id": id}, {"_id": 0})

@api_router.delete("/contacts/{id}")
async def delete_contact(id: str):
    result = await db.contacts.delete_one({"id": id})
    if result.deleted_count == 0:
        raise HTTPException(404, "Contact not found")
    return {"message": "Deleted successfully"}

# Include the routers

# --------------------------------------------------------------------------- #
# TEST TEMPLATES endpoints
# --------------------------------------------------------------------------- #

@api_router.get("/test-templates/paginated", response_model=PaginatedTestTemplates)
async def get_test_templates_paginated(
    skip: int = 0,
    limit: int = 20,
    search: Optional[str] = None,
    sortField: Optional[str] = "created_at",
    sortOrder: Optional[str] = "desc"
):
    query = {}
    if search:
        query = {"test_name": {"$regex": search, "$options": "i"}}
    
    sort_dir = -1 if sortOrder == "desc" else 1
    cursor = db.test_templates.find(query).sort(sortField, sort_dir).skip(skip).limit(limit)
    items = await cursor.to_list(length=limit)
    total = await db.test_templates.count_documents(query)
    
    for item in items:
        item["id"] = str(item.pop("_id"))
    
    return {"data": items, "total": total}

@api_router.get("/test-templates", response_model=List[TestTemplate])
async def get_test_templates(job_type: Optional[str] = None, job_sub_type: Optional[str] = None):
    query = {}
    if job_type:
        query["job_type"] = job_type
    if job_sub_type is not None:
        if job_sub_type == "":
            query["$or"] = [{"job_sub_type": ""}, {"job_sub_type": {"$exists": False}}]
        else:
            query["job_sub_type"] = job_sub_type
        
    cursor = db.test_templates.find(query)
    items = await cursor.to_list(length=None)
    for item in items:
        item["id"] = str(item.pop("_id"))
    return items

@api_router.get("/test-templates/{id}", response_model=TestTemplate)
async def get_test_template(id: str):
    from bson import ObjectId
    item = await db.test_templates.find_one({"_id": ObjectId(id)})
    if not item:
        raise HTTPException(status_code=404, detail="TestTemplate not found")
    item["id"] = str(item.pop("_id"))
    return item

@api_router.post("/test-templates", response_model=TestTemplate)
async def create_test_template(
    template_in: TestTemplateIn, 
    current_user: dict = Depends(auth_module.get_current_user)
):
    doc = template_in.model_dump()
    doc["created_at"] = datetime.now(timezone.utc).isoformat()
    doc["created_by_user_id"] = current_user["id"]
    doc["created_by_username"] = current_user.get("username", "")
    doc["last_edited_at"] = doc["created_at"]
    doc["last_edited_by_user_id"] = current_user["id"]
    doc["last_edited_by_username"] = current_user.get("username", "")
    
    result = await db.test_templates.insert_one(doc)
    doc["id"] = str(result.inserted_id)
    return doc

@api_router.put("/test-templates/{id}", response_model=TestTemplate)
async def update_test_template(
    id: str, 
    template_in: TestTemplateIn,
    current_user: dict = Depends(auth_module.get_current_user)
):
    from bson import ObjectId
    update_data = template_in.model_dump()
    update_data["last_edited_at"] = datetime.now(timezone.utc).isoformat()
    update_data["last_edited_by_user_id"] = current_user["id"]
    update_data["last_edited_by_username"] = current_user.get("username", "")
    
    result = await db.test_templates.update_one(
        {"_id": ObjectId(id)},
        {"$set": update_data}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="TestTemplate not found")
        
    doc = await db.test_templates.find_one({"_id": ObjectId(id)})
    doc["id"] = str(doc.pop("_id"))
    return doc

@api_router.delete("/test-templates/{id}")
async def delete_test_template(id: str):
    from bson import ObjectId
    result = await db.test_templates.delete_one({"_id": ObjectId(id)})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="TestTemplate not found")
    return {"ok": True}

# --------------------------------------------------------------------------- #
# TEST IMAGES endpoints (Base64 storage)
# --------------------------------------------------------------------------- #

TEST_IMAGE_UPLOAD_DIR = UPLOAD_ROOT / "test-images"
AUDIT_JOB_UPLOAD_DIR = UPLOAD_ROOT / "auditjobs"
AUDIT_JOB_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
TEST_IMAGE_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ITEM_IMAGE_UPLOAD_DIR = UPLOAD_ROOT / "item-images"
ITEM_IMAGE_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

class Base64ImageUpload(BaseModel):
    base64: str
    filename: str

@api_router.post("/test-images/upload")
async def upload_test_image_base64(data: Base64ImageUpload):
    import uuid
    import time
    
    # Store the base64 string directly into a .b64 file
    ext = ".b64"
    if "." in data.filename:
        fname = data.filename.rsplit(".", 1)[0]
    else:
        fname = data.filename
        
    import re
    fname = re.sub(r'[^a-zA-Z0-9_-]', '_', fname)
    final_name = f"{fname}_{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"
    
    fpath = TEST_IMAGE_UPLOAD_DIR / final_name
    
    with open(fpath, "w", encoding="utf-8") as f:
        f.write(data.base64)
        
    try:
        await _photo_bucket.upload_from_stream(
            final_name,
            io.BytesIO(data.base64.encode("utf-8")),
            metadata={"content_type": "text/plain", "original_name": data.filename}
        )
    except Exception as e:
        print(f"[upload] GridFS storage failed for {final_name}: {e}")
        
    return {"url": f"/api/uploads/test-images/{final_name}", "filename": final_name}

@api_router.post("/item-images/upload")
async def upload_item_image_base64(data: Base64ImageUpload):
    import uuid
    import time
    
    # Store the base64 string directly into a .b64 file
    ext = ".b64"
    if "." in data.filename:
        fname = data.filename.rsplit(".", 1)[0]
    else:
        fname = data.filename
        
    import re
    fname = re.sub(r'[^a-zA-Z0-9_-]', '_', fname)
    final_name = f"{fname}_{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"
    
    fpath = ITEM_IMAGE_UPLOAD_DIR / final_name
    
    with open(fpath, "w", encoding="utf-8") as f:
        f.write(data.base64)
        
    try:
        await _photo_bucket.upload_from_stream(
            final_name,
            io.BytesIO(data.base64.encode("utf-8")),
            metadata={"content_type": "text/plain", "original_name": data.filename}
        )
    except Exception as e:
        print(f"[upload] GridFS storage failed for {final_name}: {e}")
        
    return {"url": f"/api/uploads/item-images/{final_name}", "filename": final_name}

@auth_public_router.get("/uploads/test-images/{filename}")
async def get_test_image(filename: str):
    fpath = TEST_IMAGE_UPLOAD_DIR / filename
    if not fpath.exists() and _photo_bucket:
        try:
            grid_out = await _photo_bucket.open_download_stream_by_name(filename)
            bdata = await grid_out.read()
            if bdata:
                TEST_IMAGE_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                if filename.endswith(".b64"):
                    with open(fpath, "w", encoding="utf-8") as f:
                        f.write(bdata.decode("utf-8", errors="ignore"))
                else:
                    with open(fpath, "wb") as f:
                        f.write(bdata)
        except Exception as e:
            print(f"[get_test_image] GridFS download failed for {filename}: {e}")
            
    if not fpath.exists():
        raise HTTPException(404, "Image not found")
        
    if fpath.suffix.lower() in [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"]:
        from fastapi.responses import FileResponse
        return FileResponse(fpath)
        
    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
        b64_content = f.read()
        
    if "," in b64_content and b64_content.startswith("data:"):
        header, b64_str = b64_content.split(",", 1)
        media_type = header.split(";", 1)[0].replace("data:", "") or "image/jpeg"
    else:
        b64_str = b64_content
        media_type = "image/jpeg"
        
    import base64
    from fastapi.responses import Response
    try:
        img_bytes = base64.b64decode(b64_str)
        return Response(content=img_bytes, media_type=media_type)
    except Exception:
        return {"base64": b64_content, "filename": filename}

@auth_public_router.get("/uploads/item-images/{filename}")
async def get_item_image(filename: str):
    fpath = ITEM_IMAGE_UPLOAD_DIR / filename
    if not fpath.exists() and _photo_bucket:
        try:
            grid_out = await _photo_bucket.open_download_stream_by_name(filename)
            bdata = await grid_out.read()
            if bdata:
                ITEM_IMAGE_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                if filename.endswith(".b64"):
                    with open(fpath, "w", encoding="utf-8") as f:
                        f.write(bdata.decode("utf-8", errors="ignore"))
                else:
                    with open(fpath, "wb") as f:
                        f.write(bdata)
        except Exception as e:
            print(f"[get_item_image] GridFS download failed for {filename}: {e}")

    if not fpath.exists():
        raise HTTPException(404, "Image not found")
        
    if fpath.suffix.lower() in [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"]:
        from fastapi.responses import FileResponse
        return FileResponse(fpath)
        
    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
        b64_content = f.read()
        
    if "," in b64_content and b64_content.startswith("data:"):
        header, b64_str = b64_content.split(",", 1)
        media_type = header.split(";", 1)[0].replace("data:", "") or "image/jpeg"
    else:
        b64_str = b64_content
        media_type = "image/jpeg"
        
    import base64
    from fastapi.responses import Response
    try:
        img_bytes = base64.b64decode(b64_str)
        return Response(content=img_bytes, media_type=media_type)
    except Exception:
        return {"base64": b64_content, "filename": filename}

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@app.on_event("startup")
async def on_startup():
    global _photo_bucket
    global _receipt_bucket
    _photo_bucket = AsyncIOMotorGridFSBucket(db, bucket_name="site_visit_photos")
    _receipt_bucket = AsyncIOMotorGridFSBucket(db, bucket_name="receipt_attachments")
    # Backfill: link site visits saved without a project when their job no. matches exactly one project (idempotent)
    try:
        loose = await db.site_visits.find(
            {"project_id": {"$in": [None, ""]}, "job_no": {"$nin": [None, ""]}},
            {"_id": 0, "id": 1, "job_no": 1, "created_at": 1}).to_list(length=None)
        loose.sort(key=lambda x: str(x.get("created_at") or ""))
        linked = 0
        for v in loose:
            pid = await _project_id_for_job_no(v.get("job_no"))
            if pid:
                n = await _project_visit_no(pid)
                await db.site_visits.update_one({"id": v["id"]}, {"$set": {"project_id": pid, "project_visit_no": n}})
                linked += 1
        if linked:
            logger.info(f"Linked {linked} site visits to projects by job no.")
    except Exception as e:
        logger.warning(f"site visit link backfill skipped: {e}")
    # One-time backfill: per-project visit numbers for legacy site visits (idempotent)
    try:
        legacy = await db.site_visits.find(
            {"project_id": {"$nin": [None, ""]}, "project_visit_no": {"$in": [None, 0]}},
            {"_id": 0, "id": 1, "project_id": 1}).to_list(length=None)
        for pid in {v["project_id"] for v in legacy}:
            vs = await db.site_visits.find({"project_id": pid}, {"_id": 0, "id": 1, "created_at": 1, "project_visit_no": 1}).to_list(length=None)
            vs.sort(key=lambda x: str(x.get("created_at") or ""))
            n = 0
            for v in vs:
                n += 1
                if not v.get("project_visit_no"):
                    await db.site_visits.update_one({"id": v["id"]}, {"$set": {"project_visit_no": n}})
        if legacy:
            logger.info(f"Backfilled project_visit_no for {len(legacy)} site visits")
    except Exception as e:
        logger.warning(f"project_visit_no backfill skipped: {e}")
    # Auto-seed demo data on first run
    try:
        if await db.projects.count_documents({}) == 0:
            logger.info("Seeding demo data on startup...")
            await seed_demo()
        # Separately seed offers if missing (back-compat for existing DBs)
        if await db.offers.count_documents({}) == 0:
            logger.info("Seeding demo offers...")
            clients = await db.clients.find({}, {"_id": 0, "id": 1, "name": 1}).to_list(10)
            if clients:
                sample_offers = [
                    {"offer_type": "Audit", "custom_type": "", "client_id": clients[min(1, len(clients)-1)]["id"],
                     "description": "RCC-Basic-Audit of Row House",
                     "site_location": "Plot 44, Sector 4, Koparkhairane, Navi Mumbai",
                     "base_amount": 28000.0, "gst_percent": 18.0,
                     "file_path": "D:\\CreatorConsultant\\Offers\\2026\\STR-AUDIT-2026-023.pdf",
                     "status": "Pending", "reference_no": "STR/AUDIT/2026/023",
                     "notes": "Half cell + Rebound Hammer + Carbonation + UPV. 50% advance."},
                    {"offer_type": "Steel", "custom_type": "", "client_id": clients[min(2, len(clients)-1)]["id"],
                     "description": "MS Structural Design & Consultancy",
                     "site_location": "TTC IND. Area, Rabale MIDC, Navi Mumbai",
                     "base_amount": 200000.0, "gst_percent": 18.0,
                     "file_path": "D:\\CreatorConsultant\\Offers\\2025\\STR-QUOT-2025-160.pdf",
                     "status": "Pending", "reference_no": "STR/QUOT/2025/160",
                     "notes": "20,000 sq.ft. @ Rs 10/sq.ft."},
                    {"offer_type": "Other", "custom_type": "PMC", "client_id": clients[min(3, len(clients)-1)]["id"],
                     "description": "Project Management Consultancy",
                     "site_location": "Novo Rabale MIDC",
                     "base_amount": 150000.0, "gst_percent": 18.0,
                     "file_path": "D:\\CreatorConsultant\\Offers\\2026\\PMC-offer.pdf",
                     "status": "Pending", "reference_no": "STR/PMC/2026/005",
                     "notes": "Quarterly site visits + BOQ review"},
                ]
                for o in sample_offers:
                    od = {**o, "id": _new_id(), "offer_code": await _next_offer_code(),
                          "offer_date": _now(), "linked_project_id": None, "linked_project_code": "",
                          "created_at": _now()}
                    await _enrich_offer(od)
                    await db.offers.insert_one(od.copy())
    except Exception as e:
        logger.error(f"Seed error: {e}")
    # Seed taxes
    try:
        await _seed_tax_categories_if_missing()
        await _seed_sales_tax_templates_if_missing()
    except Exception as e:
        logger.error(f"Taxes seed error: {e}")

    # Seed default document types if missing
    try:
        await _seed_document_types_if_missing()
    except Exception as e:
        logger.error(f"Document types seed error: {e}")

    # Seed default site-visit inspection templates if missing
    try:
        await _seed_sv_templates_if_missing()
    except Exception as e:
        logger.error(f"Site visit templates seed error: {e}")

    # Ensure VAPID keypair exists for Web Push (auto-generates on first run)
    try:
        await _ensure_vapid_keys()
    except Exception as e:
        logger.error(f"VAPID init error: {e}")

    # Start Google Drive auto-backup scheduler
    try:
        await backup_module.start_scheduler()
    except Exception as e:
        logger.error(f"Failed to start backup scheduler: {e}")

    # Start daily housekeeping (cleanup of old read notifications)
    try:
        _start_housekeeping_scheduler()
    except Exception as e:
        logger.error(f"Housekeeping scheduler init failed: {e}")

    # Seed/refresh the admin account from .env
    try:
        await auth_module.seed_admin()
        await auth_module.backfill_user_colors()
    except Exception as e:
        logger.error(f"Admin seed failed: {e}")

    # Seed company details if missing
    try:
        await seed_company_details()
    except Exception as e:
        logger.error(f"Company details seed failed: {e}")

    # Seed invoice counters if missing
    try:
        await db.counters.update_one(
            {"_id": "proforma_invoice"},
            {"$setOnInsert": {"seq": 46}},
            upsert=True
        )
        await db.counters.update_one(
            {"_id": "tax_invoice"},
            {"$setOnInsert": {"seq": 57}},
            upsert=True
        )
    except Exception as e:
        logger.error(f"Invoice counters seed failed: {e}")

    # Auto-migrate legacy accounting tasks
    try:
        accounting_tasks = await db.tasks.find({"category": "accounting"}).to_list(None)
        for t in accounting_tasks:
            set_fields = {}
            if t.get("description") and not t.get("notes"):
                set_fields["notes"] = t["description"]
            if t.get("due_date") and not t.get("follow_up_date"):
                set_fields["follow_up_date"] = t["due_date"]
            if t.get("status") == "in progress":
                set_fields["status"] = "follow up required"
            if set_fields:
                await db.tasks.update_one({"_id": t["_id"]}, {"$set": set_fields})
        logger.info("Checked/migrated legacy accounting tasks")
        eng_res = await db.tasks.update_many(
            {"category": "engineering", "$or": [{"status": {"$in": ["pending", "", None]}}, {"status": {"$exists": False}}]},
            {"$set": {"status": "in progress"}},
        )
        if eng_res.modified_count:
            logger.info(f"Migrated {eng_res.modified_count} engineering tasks from pending → in progress")
    except Exception as e:
        logger.error(f"Accounting tasks migration failed: {e}")


@app.on_event("shutdown")
async def shutdown_db_client():
    try:
        await backup_module.stop_scheduler()
    except Exception:
        pass
    try:
        _stop_housekeeping_scheduler()
    except Exception:
        pass
    client.close()


@api_router.post("/auditjobs/upload")
async def upload_auditjob_image_base64(data: Base64ImageUpload):
    import uuid
    import time
    
    ext = ".b64"
    if "." in data.filename:
        fname = data.filename.rsplit(".", 1)[0]
    else:
        fname = data.filename
        
    import re
    fname = re.sub(r'[^a-zA-Z0-9_-]', '_', fname)
    final_name = f"{fname}_{int(time.time())}_{uuid.uuid4().hex[:6]}{ext}"
    
    fpath = AUDIT_JOB_UPLOAD_DIR / final_name
    
    with open(fpath, "w", encoding="utf-8") as f:
        f.write(data.base64)
        
    return {"url": f"/api/uploads/auditjobs/{final_name}", "filename": final_name}


@auth_public_router.get("/uploads/auditjobs/{filename}")
async def get_auditjob_image(filename: str):
    fpath = AUDIT_JOB_UPLOAD_DIR / filename
    if not fpath.exists():
        raise HTTPException(404, "Image not found")
        
    if fpath.suffix.lower() in [".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"]:
        from fastapi.responses import FileResponse
        return FileResponse(fpath)
        
    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
        b64_content = f.read()
        
    if "," in b64_content and b64_content.startswith("data:"):
        header, b64_str = b64_content.split(",", 1)
        media_type = header.split(";", 1)[0].replace("data:", "") or "image/jpeg"
    else:
        b64_str = b64_content
        media_type = "image/jpeg"
        
    import base64
    from fastapi.responses import Response
    return Response(content=base64.b64decode(b64_str), media_type=media_type)

app.include_router(auth_public_router)
app.include_router(api_router)

# Static file mount for uploaded site-visit photos. Served at /api/uploads/site-visits/<fname>
# (mounted AFTER the api_router so explicit endpoints take precedence)
app.mount("/api/uploads", StaticFiles(directory=str(UPLOAD_ROOT)), name="uploads")

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    import logging
    logging.error(f"Validation error for {request.url}: {exc.errors()}")
    with open("validation_errors.log", "a") as f:
        f.write(f"URL: {request.url}\nErrors: {exc.errors()}\nBody: {exc.body}\n\n")
    return JSONResponse(
        status_code=422,
        content={"detail": exc.errors(), "body": exc.body},
    )
