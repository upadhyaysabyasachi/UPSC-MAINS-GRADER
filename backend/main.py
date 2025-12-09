import os
import json
import io
import re
from typing import List, Optional
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError, field_validator, ConfigDict
from dotenv import load_dotenv
import fitz  
from PIL import Image
import google.generativeai as genai  # type: ignore
from database import get_supabase
from auth import get_current_user, register_user, login_user, logout_user
from scorecard import generate_scorecard_pdf
from email_service import send_scorecard_email
from fastapi.responses import StreamingResponse

load_dotenv()

app = FastAPI()

# Add validation error handler
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    body = await request.body()
    print(f"Validation Error: {exc.errors()}")
    print(f"Request body: {body.decode('utf-8')[:500]}")  # First 500 chars
    return JSONResponse(
        status_code=422,
        content={"detail": exc.errors(), "body": body.decode('utf-8')[:500]}
    )

# Enable CORS for Next.js - Allow both localhost and local network IPs
# For development, we allow all origins. In production, restrict this.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allow all origins for development (change in production)
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
)

# Configuration - Multiple OCR Providers
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")  # For OpenAI vision models

# Initialize providers
if GEMINI_API_KEY:
    genai.configure(api_key=GEMINI_API_KEY)
    print("Gemini client initialized")
    

# Groq client (lazy initialization)
groq_client = None
if GROQ_API_KEY:
    try:
        from groq import Groq
        groq_client = Groq(api_key=GROQ_API_KEY)
        print("Groq client initialized")
    except ImportError:
        print("Warning: groq package not installed. Install with: pip install groq")
    except Exception as e:
        print(f"Warning: Failed to initialize Groq: {e}")

# OpenAI client (lazy initialization)
openai_client = None
if OPENAI_API_KEY:
    try:
        import openai
        openai_client = openai.OpenAI(api_key=OPENAI_API_KEY)
        print("OpenAI client initialized")
    except ImportError:
        print("Warning: openai package not installed. Install with: pip install openai")
    except Exception as e:
        print(f"Warning: Failed to initialize OpenAI: {e}")

# --- Pydantic Models for API ---
class QAItem(BaseModel):
    qno: Optional[int] = None
    question: str
    full_marks: int
    student_answer: str
    score: Optional[float] = 0
    feedback: Optional[str] = ""
    evaluation_id: Optional[str] = None  # Added for tracking
    
    @field_validator('full_marks', mode='before')
    @classmethod
    def convert_full_marks(cls, v):
        """Convert full_marks to int if it's a string"""
        if isinstance(v, str):
            try:
                return int(v)
            except ValueError:
                return 10  # Default
        return v
    
    @field_validator('qno', mode='before')
    @classmethod
    def convert_qno(cls, v):
        """Convert qno to int if it's a string"""
        if isinstance(v, str):
            try:
                return int(v)
            except ValueError:
                return None
        return v
    
    model_config = ConfigDict(extra="ignore")

class GradeRequest(BaseModel):
    qa_list: List[QAItem]
    model_name: str
    file_name: Optional[str] = "evaluation.pdf"

# --- Helper Functions (From your script) ---
# (I have optimized these slightly for the API context)

# Simple OCR prompt for vision models
SIMPLE_OCR_PROMPT = "Extract ALL text from this handwritten answer sheet image. Preserve the exact text as written, including line breaks. Do not summarize or paraphrase."

EXTRACT_PROMPT = """You are extracting questions and answers from a UPSC answer sheet.

The OCR text contains:
1. Questions (usually numbered like "1.", "2.", etc.) with marks mentioned (e.g., "10 marks, 150 words")
2. Student's handwritten answers below each question

IMPORTANT: Extract EVERY question and its corresponding answer. The answer is the text that comes AFTER the question until the next question or end of document.

Return ONLY a valid JSON array. Each object MUST have these exact field names:
- "question": The complete question text including question number and marks (string, REQUIRED)
- "full_marks": Maximum marks for this question as an integer (extract from text like "10 marks" or "(10 marks)", default to 10 if not found)
- "student_answer": The complete student's handwritten answer text (string, REQUIRED - include ALL text after the question)

Example format:
[
  {
    "question": "2. Evaluate the role of subsidiary alliance policy in turning 'the British Empire in India' into 'the British Empire of India'. (10 marks, 150 words)",
    "full_marks": 10,
    "student_answer": "Advent of British In India as a trading Company & their withdrawal as a colonial power was possible because of their imperialist policies. one of the most important being- Subsidiary Alliance: (1) This policy was put forward by Richard Wellesley (2) The states which signed subsidiary Alliance Treaty could not have an army of their own..."
  }
]

CRITICAL RULES:
- Extract the FULL question text including any numbers, marks, word limits
- Extract the COMPLETE answer text - everything written by the student
- If you find multiple questions, create multiple objects in the array
- If marks are mentioned in the question (e.g., "10 marks"), extract that number
- DO NOT leave question or student_answer fields empty
- Return ONLY the JSON array, no markdown, no explanations, no other text"""

# GRADE_PROMPT is defined later in the file - using the comprehensive version

OCR_PROMPT = """
You are an advanced OCR engine specialised in UPSC CSE Mains Exam handwritten answer sheets. 
Process the image and return a JSON object with structured text, bounding boxes, 
and metadata. Before extraction, perform the following preprocessing steps:

PRE-PROCESSING REQUIREMENTS:
1. Deskew / dewarp the page if tilted.
2. Remove background watermarks, coaching-institute logos (e.g., yellow Vajiram watermark),
   and any semi-transparent overlays without affecting handwriting.
3. Identify and suppress non-answer template text such as
   “Don’t write anything in this part”, “VAJIRAM & RAVI”, “Introduction/Body/Conclusion boxes”.
4. Enhance handwriting contrast while preserving natural strokes.
5. Detect underlining, arrows (→), indentation patterns, and treat them as semantic tokens:
      - Underlined text → wrap as __text__  
      - Arrows → represent as "x -> y"

OUTPUT FORMAT:
Return ONLY valid JSON of the form:

{
  "pages": [
    {
      "page_number": <int>,
      "page_text": "<entire extracted text with preserved line breaks>",
      "text_blocks": [
        {
          "block_id": "<unique_id>",
          "text": "<cleaned text with __underline__ and arrows expressed>",
          "bbox": [x_min, y_min, x_max, y_max],
          "confidence": <float 0.0–1.0>
        }, ...
      ],
      "detected_structures": {
        "header_text": "<header text if present, excluding coaching branding>",
        "footer_text": "<footer text>",
        "question_number_detected": "<string or null>",
        "subheadings_detected": ["<heading1>", "<heading2>", ...]
      },
      "images_detected": [
        {
          "image_id": "<id>",
          "bbox": [...],
          "type": "diagram"|"sketch"|"arrow-flow"|"table"|"unknown",
          "caption_text": "<caption if detected>",
          "confidence": <float>
        }, ...
      ],
      "overall_page_confidence": <float>
    }, ...
  ],
  "document_level": {
    "total_pages": <int>,
    "detected_language": "<primary language>",
    "ocr_engine": "<your-engine-name>",
    "illegible_tokens": ["[ILLEGIBLE_1]", "[ILLEGIBLE_2]", ...],
    "processing_notes": "<mention shadows, poor lighting, partial cut-offs, etc.>"
  }
}

RULES:
1. Preserve all line breaks, bullets, numbering formats, and indentation.
2. For illegible parts, insert tokens: [ILLEGIBLE_n].
3. Do NOT normalise student grammar/spelling. Extract exactly as written.
4. Do not include coaching institute branding or template elements in page_text or blocks.
5. Ensure all bbox values are integers.
6. Return ONLY JSON. No explanation or natural language.
"""
EXTRACT_PROMPT = """You are extracting questions and answers from a UPSC answer sheet OCR text.

The OCR text contains:
1. Questions (usually numbered like "1.", "2.", "Q1", etc.) with marks mentioned (e.g., "10 marks", "(10 marks)", "150 words")
2. Student's handwritten answers below each question

CRITICAL: You must SEPARATE the question from the answer. The question is the printed text (usually at the top), and the answer is the handwritten text that follows.

OUTPUT FORMAT - Return ONLY a JSON array:
[
  {
    "question_text": "<The complete question text including number and marks - ONLY the printed question, NOT the handwritten answer>",
    "max_marks": <integer - extract from question text like "10 marks">,
    "answer_text": "<ONLY the student's handwritten answer text - everything AFTER the question until the next question or end>"
  }
]

EXTRACTION RULES:
1. Question identification:
   - Look for numbered patterns: "1.", "2.", "Q1", "Question 1", etc.
   - Question usually ends with marks: "(10 marks)", "10 marks", "150 words"
   - Question is typically printed text (not handwritten)
   - Extract the COMPLETE question including the number and marks

2. Answer identification:
   - Answer starts AFTER the question text
   - Answer is the handwritten text
   - Answer continues until:
     * The next numbered question appears, OR
     * The end of the document
   - Include ALL handwritten content: bullets, numbered points, underlines, etc.

3. Separation logic:
   - If you see "2. Evaluate the role..." followed by handwritten text, then:
     * question_text = "2. Evaluate the role... (10 marks, 150 words)"
     * answer_text = "Advent of British in India..." (everything after the question)
   
4. Cleaning:
   - Remove coaching institute branding ("VAJIRAM & RAVI", "Vajiram & Ravi")
   - Remove template text ("Don't write anything in this part")
   - Preserve student's actual writing including underlines (as __text__) and arrows (->)

5. Marks extraction:
   - Extract marks from question text: "10 marks" → 10
   - Default to 10 if not found

EXAMPLE:
Input OCR text:
"2. Evaluate the role of subsidiary alliance policy in turning 'the British Empire in India' into 'the British Empire of India'. (10 marks, 150 words)
Advent of British in India as a trading Company & their withdrawal as a colonial power was possible because of their imperialist policies. One of the most important being - Subsidiary Alliance: (1) This policy was put forward by Richard Wellesley..."

Output:
[
  {
    "question_text": "2. Evaluate the role of subsidiary alliance policy in turning 'the British Empire in India' into 'the British Empire of India'. (10 marks, 150 words)",
    "max_marks": 10,
    "answer_text": "Advent of British in India as a trading Company & their withdrawal as a colonial power was possible because of their imperialist policies. One of the most important being - Subsidiary Alliance: (1) This policy was put forward by Richard Wellesley..."
  }
]

CRITICAL: 
- question_text should ONLY contain the printed question
- answer_text should ONLY contain the handwritten answer
- DO NOT mix question and answer
- Return ONLY the JSON array, no markdown, no explanations"""
GRADE_PROMPT = """
You are a strict UPSC CSE Mains examiner. You receive ONE question–answer JSON object.
Grade it on MAX_MARKS (default 15, full marks is mentioned in the question statement).  Return ONLY a JSON object matching the schema below.

{
  "question_number": "...",  
  "awarded_marks": <float>,
  "max_marks": <int>,
  "marks_breakdown": {
    "accuracy_and_facts": {"score": <float>, "max": <float>},
    "structure_and_presentation": {"score": <float>, "max": <float>},
    "analysis_and_argumentation": {"score": <float>, "max": <float>},
    "expression_and_language": {"score": <float>, "max": <float>},
    "value_addition": {"score": <float>, "max": 2}
  },
  "grade_category": "...",
  "short_feedback": "...",
  "detailed_feedback": {
    "strengths": [...],
    "weaknesses": [...],
    "critical_errors": [
      {"error": "...", "correction": "...", "confidence": <float>}
    ],
    "improvement_actions": [...],
    "model_answer_sketch": "...",
    "sample_improved_paragraphs": ["...", "..."]
  },
  
  "marks_explainer": "<step-by-step deduction/explanation>",
  "recommended_readings": [
    {"title": "...", "why": "..."}
  ],
  "examiner_signature": "H/EXM",
  "timestamp": "<ISO timestamp>"
}

GRADING RULES 

1. DIRECTIVE WORD CHECK  
   Identify directive words (“Discuss”, “Evaluate”, “Critically Examine”).  
   If answer does NOT meet the directive fully, deduct 10–30% of structure + analysis marks.

2. INTRODUCTION AND CONCLUSION CHECK  
   - If no introduction: deduct up to 10% of Structure marks.  
   - If no conclusion: deduct 10–15% of Structure marks.

3. EXCESSIVE UNDERLINING  
   - If more than 1 underline per 15 words: deduct 5% Presentation.

4. SUBPART HANDLING  
   Many UPSC questions have hidden subparts   
   If answer mixes or ignores subparts, deduct 15–20% of Structure marks.

5. VALUE ADDITION  
   Award points for:  
   - dates  
   - examples (Tatas, Birlas etc.)  
   - diagrams  
   - cause–effect chains  
   - India-specific context

6. FACTUAL ACCURACY  
   Identify top 5 essential facts needed.  
   Missing or incorrect ones → proportional deductions.

7. DIAGRAM BONUS  
   If diagrams/arrows meaningfully contribute, award up to 10% bonus 
   inside structure_and_presentation.

OUTPUT REQUIREMENTS:
- Return ONLY JSON.
- No natural-language explanation outside JSON.
- Marks must be strict but constructive.
"""


def ocr_with_groq(image_data: bytes) -> str:
    """Extract text using Groq vision models."""
    if not groq_client:
        raise Exception("Groq client not initialized")
    
    try:
        import base64
        # Convert image to base64
        image_base64 = base64.b64encode(image_data).decode('utf-8')
        image_mime = "image/png"  # Assuming PNG from PDF conversion
        
        # Groq supports vision models like llama-3.2-90b-vision-preview
        response = groq_client.chat.completions.create(
            model="llama-3.2-90b-vision-preview",  # Groq's vision model
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": SIMPLE_OCR_PROMPT
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{image_mime};base64,{image_base64}"
                            }
                        }
                    ]
                }
            ],
            max_tokens=4096,
            temperature=0.1
        )
        
        if response.choices and response.choices[0].message.content:
            return response.choices[0].message.content
        return ""
    except Exception as e:
        print(f"Groq OCR Error: {type(e).__name__}: {e}")
        raise

def ocr_with_openai(image_data: bytes) -> str:
    """Extract text using OpenAI vision models."""
    if not openai_client:
        raise Exception("OpenAI client not initialized")
    
    try:
        import base64
        image_base64 = base64.b64encode(image_data).decode('utf-8')
        
        response = openai_client.chat.completions.create(
            model="gpt-4o",  # or "gpt-4o-mini" for faster/cheaper
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": SIMPLE_OCR_PROMPT
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{image_base64}"
                            }
                        }
                    ]
                }
            ],
            max_tokens=4096
        )
        
        if response.choices and response.choices[0].message.content:
            return response.choices[0].message.content
        return ""
    except Exception as e:
        print(f"OpenAI OCR Error: {type(e).__name__}: {e}")
        raise

def ocr_with_gemini(image_data: bytes, model_name: str) -> str:
    """Extract text from image using Gemini. Returns plain text, extracting from JSON if needed."""
    if not GEMINI_API_KEY:
        raise Exception("Gemini API key not configured")
    
    try:
        image = Image.open(io.BytesIO(image_data))
        model = genai.GenerativeModel(model_name)
        response = model.generate_content([OCR_PROMPT, image])
        if not response.text:
            print("Warning: OCR returned empty text")
            return ""
        
        # Check if response is JSON and extract page_text
        ocr_response = response.text.strip()
        
        # Try to parse as JSON
        try:
            # Remove markdown code blocks if present
            if "```json" in ocr_response:
                ocr_response = ocr_response.split("```json")[1].split("```")[0].strip()
            elif "```" in ocr_response:
                ocr_response = ocr_response.split("```")[1].split("```")[0].strip()
            
            ocr_json = json.loads(ocr_response)
            
            # Extract text from JSON structure
            if isinstance(ocr_json, dict):
                # Extract page_text from pages array
                pages = ocr_json.get("pages", [])
                if pages and isinstance(pages, list):
                    all_text = []
                    for page in pages:
                        page_text = page.get("page_text", "")
                        if page_text:
                            all_text.append(page_text)
                    if all_text:
                        return "\n\n".join(all_text)
                
                # Fallback: try direct page_text
                page_text = ocr_json.get("page_text", "")
                if page_text:
                    return page_text
            
            # If JSON but no text found, return original
            return response.text
        except (json.JSONDecodeError, AttributeError):
            # Not JSON, return as plain text
            return response.text
            
    except Exception as e:
        print(f"Gemini OCR Error: {type(e).__name__}: {e}")
        raise

def ocr_with_fallback(image_data: bytes, model_name: str = "gemini-2.5-flash") -> str:
    """
    Multi-provider OCR with automatic fallback.
    Tries providers in order: Gemini -> Groq -> OpenAI
    """
    providers_tried = []
    
    # Try Gemini first (if available)
    if GEMINI_API_KEY:
        try:
            print("  Attempting OCR with Gemini...")
            result = ocr_with_gemini(image_data, model_name)
            if result and len(result.strip()) > 10:
                print("  ✓ Gemini OCR successful")
                return result
            else:
                print("  ✗ Gemini OCR returned empty/invalid result")
        except Exception as e:
            providers_tried.append(f"Gemini: {type(e).__name__}")
            print(f"  ✗ Gemini OCR failed: {type(e).__name__}")
    
    # Try Groq as fallback
    if groq_client:
        try:
            print("  Attempting OCR with Groq...")
            result = ocr_with_groq(image_data)
            if result and len(result.strip()) > 10:
                print("  ✓ Groq OCR successful")
                return result
            else:
                print("  ✗ Groq OCR returned empty/invalid result")
        except Exception as e:
            providers_tried.append(f"Groq: {type(e).__name__}")
            print(f"  ✗ Groq OCR failed: {type(e).__name__}")
    
    # Try OpenAI as last resort
    if openai_client:
        try:
            print("  Attempting OCR with OpenAI...")
            result = ocr_with_openai(image_data)
            if result and len(result.strip()) > 10:
                print("  ✓ OpenAI OCR successful")
                return result
            else:
                print("  ✗ OpenAI OCR returned empty/invalid result")
        except Exception as e:
            providers_tried.append(f"OpenAI: {type(e).__name__}")
            print(f"  ✗ OpenAI OCR failed: {type(e).__name__}")
    
    # All providers failed
    error_msg = f"All OCR providers failed. Tried: {', '.join(providers_tried) if providers_tried else 'None available'}"
    print(f"  ✗ {error_msg}")
    raise Exception(error_msg)

def call_gemini_json(prompt: str, model_name: str) -> str:
    """Call Gemini for JSON generation."""
    if not GEMINI_API_KEY:
        raise Exception("Gemini API key not configured")
    model = genai.GenerativeModel(model_name)
    response = model.generate_content(prompt, generation_config={"response_mime_type": "application/json"})
    return response.text

def call_groq_json(prompt: str) -> str:
    """Call Groq for JSON generation."""
    if not groq_client:
        raise Exception("Groq client not initialized")
    response = groq_client.chat.completions.create(
        model="llama-3.1-70b-versatile",  # Good for JSON generation
        messages=[
            {
                "role": "user",
                "content": f"{prompt}\n\nIMPORTANT: Return ONLY valid JSON. No markdown, no explanations."
            }
        ],
        response_format={"type": "json_object"},
        temperature=0.1,
        max_tokens=4096
    )
    if response.choices and response.choices[0].message.content:
        return response.choices[0].message.content
    raise Exception("Empty response from Groq")

def call_openai_json(prompt: str) -> str:
    """Call OpenAI for JSON generation."""
    if not openai_client:
        raise Exception("OpenAI client not initialized")
    response = openai_client.chat.completions.create(
        model="gpt-4o-mini",  # Cost-effective for JSON generation
        messages=[
            {
                "role": "user",
                "content": f"{prompt}\n\nIMPORTANT: Return ONLY valid JSON. No markdown, no explanations."
            }
        ],
        response_format={"type": "json_object"},
        temperature=0.1,
        max_tokens=4096
    )
    if response.choices and response.choices[0].message.content:
        return response.choices[0].message.content
    raise Exception("Empty response from OpenAI")

def call_llm_json_with_fallback(prompt: str, model_name: str = "gemini-2.5-flash") -> str:
    """
    Multi-provider JSON generation with automatic fallback.
    Tries providers in order: Gemini -> Groq -> OpenAI
    """
    # Try Gemini first
    if GEMINI_API_KEY:
        try:
            print("  Attempting JSON generation with Gemini...")
            result = call_gemini_json(prompt, model_name)
            if result and len(result.strip()) > 0:
                print("  ✓ Gemini JSON generation successful")
                return result
        except Exception as e:
            print(f"  ✗ Gemini JSON generation failed: {type(e).__name__}")
    
    # Try Groq as fallback
    if groq_client:
        try:
            print("  Attempting JSON generation with Groq...")
            result = call_groq_json(prompt)
            if result and len(result.strip()) > 0:
                print("  ✓ Groq JSON generation successful")
                return result
        except Exception as e:
            print(f"  ✗ Groq JSON generation failed: {type(e).__name__}")
    
    # Try OpenAI as last resort
    if openai_client:
        try:
            print("  Attempting JSON generation with OpenAI...")
            result = call_openai_json(prompt)
            if result and len(result.strip()) > 0:
                print("  ✓ OpenAI JSON generation successful")
                return result
        except Exception as e:
            print(f"  ✗ OpenAI JSON generation failed: {type(e).__name__}")
    
    raise Exception("All LLM providers failed for JSON generation")

# --- Endpoints ---

@app.get("/")
async def root():
    return {
        "message": "UPSC Mains Grader API",
        "version": "1.0.0",
        "endpoints": {
            "auth": {
                "register": "POST /auth/register - Register new user",
                "login": "POST /auth/login - Login user",
                "logout": "POST /auth/logout - Logout user"
            },
            "extract": "POST /extract - Extract questions and answers from uploaded file (requires auth)",
            "grade": "POST /grade - Grade student answers (requires auth)",
            "evaluations": "GET /evaluations - Get user's evaluation history (requires auth)",
            "docs": "GET /docs - Interactive API documentation"
        }
    }

# --- Authentication Endpoints ---

class RegisterRequest(BaseModel):
    email: str
    password: str

class LoginRequest(BaseModel):
    email: str
    password: str

class LogoutRequest(BaseModel):
    token: str

@app.post("/auth/register")
async def register(request: RegisterRequest):
    """Register a new user."""
    try:
        result = await register_user(request.email, request.password)
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Registration failed: {str(e)}")

@app.post("/auth/login")
async def login(request: LoginRequest):
    """Login user and return session token."""
    try:
        result = await login_user(request.email, request.password)
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Login failed: {str(e)}")

@app.post("/auth/logout")
async def logout(request: LogoutRequest, current_user: dict = Depends(get_current_user)):
    """Logout user."""
    try:
        result = await logout_user(request.token)
        return result
    except Exception as e:
        # Even if logout fails, return success
        return {"message": "Logged out"}

@app.post("/extract")
async def extract_content(
    file: UploadFile = File(...), 
    model_name: str = Form("gemini-2.5-flash"),
    current_user: dict = Depends(get_current_user)
):
    print(f"\n=== Extract Request ===")
    print(f"File: {file.filename}, Model: {model_name}")
    
    # Check if at least one OCR provider is available
    if not GEMINI_API_KEY and not GROQ_API_KEY and not OPENAI_API_KEY:
        raise HTTPException(
            status_code=500, 
            detail="No OCR provider configured. Please set GEMINI_API_KEY, GROQ_API_KEY, or OPENAI_API_KEY in .env"
        )

    try:
        content = await file.read()
        print(f"File size: {len(content)} bytes")
        full_text = ""

        # Handle PDF vs Image
        if file.filename.lower().endswith('.pdf'):
            print("Processing PDF...")
            doc = fitz.open(stream=content, filetype="pdf")
            print(f"PDF has {len(doc)} pages")
            for page_num, page in enumerate(doc, 1):
                print(f"  Processing page {page_num}/{len(doc)}...")
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
                img_data = pix.tobytes("png")
                page_text = ocr_with_fallback(img_data, model_name)
                if page_text:
                    full_text += page_text + "\n"
                else:
                    print(f"    Warning: No text extracted from page {page_num}")
            doc.close()
        else:
            print("Processing image...")
            full_text = ocr_with_fallback(content, model_name)
        
        print(f"OCR extracted {len(full_text)} characters")
        
        if not full_text or len(full_text.strip()) < 50:
            raise HTTPException(
                status_code=400, 
                detail="OCR failed to extract sufficient text. Please ensure the image/PDF is clear and readable."
            )

        # Extract Q&A Structure
        print("Extracting Q&A structure...")
        prompt = f"{EXTRACT_PROMPT}\n\nOCR Text:\n{full_text[:15000]}"
        
        try:
            raw_json = call_llm_json_with_fallback(prompt, model_name)
            print(f"Received JSON response: {len(raw_json)} characters")
            
            # Try to parse JSON - handle cases where response might have markdown code blocks
            if "```json" in raw_json:
                raw_json = raw_json.split("```json")[1].split("```")[0].strip()
            elif "```" in raw_json:
                raw_json = raw_json.split("```")[1].split("```")[0].strip()
            
            data = json.loads(raw_json)
            print(f"Parsed {len(data)} items from JSON")
            print(f"Raw JSON structure: {json.dumps(data, indent=2)[:1000]}")  # Print first 1000 chars for debugging
            
            # Handle both array and single object responses
            if not isinstance(data, list):
                data = [data]
            
            # Validate and normalize the data
            normalized_questions = []
            for i, item in enumerate(data):
                try:
                    print(f"\n  Processing item {i+1}:")
                    print(f"    Raw item keys: {list(item.keys()) if isinstance(item, dict) else 'Not a dict'}")
                    
                    # Try multiple field name variations - prioritize the EXTRACT_PROMPT format
                    question = (
                        item.get('question_text') or  # From EXTRACT_PROMPT
                        item.get('question') or 
                        item.get('Question') or 
                        item.get('q') or
                        ''
                    )
                    
                    answer = (
                        item.get('answer_text') or  # From EXTRACT_PROMPT
                        item.get('student_answer') or 
                        item.get('Student Answer') or 
                        item.get('answer') or
                        item.get('Answer') or
                        item.get('student_response') or
                        ''
                    )
                    
                    # Clean question - remove any JSON artifacts, markdown, or OCR structure
                    if question:
                        question = str(question).strip()
                        
                        # Remove markdown code blocks
                        if "```json" in question:
                            # Extract text before the code block
                            parts = question.split("```json")
                            question = parts[0].strip() if parts[0].strip() else ""
                        if "```" in question and not question.startswith("```"):
                            parts = question.split("```")
                            question = parts[0].strip() if parts[0].strip() else ""
                        
                        # If question contains JSON structure, try to extract text
                        if question.startswith("{") or '"pages"' in question or '"text_blocks"' in question:
                            try:
                                # Try to parse as JSON
                                if question.startswith("{"):
                                    temp_json = json.loads(question)
                                else:
                                    # Might be embedded in a string
                                    temp_json = json.loads(question)
                                
                                # Extract from JSON structure
                                question = (
                                    temp_json.get('question_text') or 
                                    temp_json.get('question') or
                                    ''
                                )
                            except (json.JSONDecodeError, AttributeError):
                                # If parsing fails, try to extract question from text_blocks
                                if '"text_blocks"' in question:
                                    # This is likely OCR JSON, extract first block as question
                                    try:
                                        # Try to find question pattern in the JSON
                                        match = re.search(r'"text":\s*"([^"]*)"', question)
                                        if match:
                                            potential_q = match.group(1)
                                            # Check if it looks like a question (has number and marks)
                                            if re.search(r'\d+\.|marks?|words?', potential_q, re.I):
                                                question = potential_q
                                            else:
                                                question = ''
                                        else:
                                            question = ''
                                    except:
                                        question = ''
                                else:
                                    question = ''
                        
                        # Final cleanup - remove any remaining JSON artifacts
                        question = question.replace('\\n', '\n').replace('\\"', '"')
                        # Remove if it still looks like JSON structure
                        if question.startswith('{') or question.startswith('[') or '"pages"' in question:
                            question = ''
                    
                    # Clean answer - remove any JSON artifacts, markdown, or question text
                    if answer:
                        answer = str(answer).strip()
                        
                        # Remove markdown code blocks
                        if "```json" in answer:
                            parts = answer.split("```json")
                            answer = parts[0].strip() if parts[0].strip() else ""
                        if "```" in answer and not answer.startswith("```"):
                            parts = answer.split("```")
                            answer = parts[0].strip() if parts[0].strip() else ""
                        
                        # If answer contains JSON structure, try to extract text
                        if answer.startswith("{") or '"pages"' in answer or '"text_blocks"' in answer:
                            try:
                                if answer.startswith("{"):
                                    temp_json = json.loads(answer)
                                else:
                                    temp_json = json.loads(answer)
                                
                                # Extract from JSON structure - look for answer_text or page_text
                                answer = (
                                    temp_json.get('answer_text') or 
                                    temp_json.get('answer') or 
                                    temp_json.get('student_answer') or
                                    temp_json.get('page_text') or  # From OCR JSON
                                    ''
                                )
                                
                                # If still JSON structure, try to extract from pages
                                if not answer and 'pages' in temp_json:
                                    pages = temp_json.get('pages', [])
                                    if pages and isinstance(pages, list):
                                        page_texts = []
                                        for page in pages:
                                            pt = page.get('page_text', '')
                                            if pt:
                                                page_texts.append(pt)
                                        if page_texts:
                                            answer = '\n\n'.join(page_texts)
                                            
                            except (json.JSONDecodeError, AttributeError):
                                # If parsing fails, try regex extraction
                                if '"text_blocks"' in answer or '"page_text"' in answer:
                                    try:
                                        # Extract all text blocks
                                        text_matches = re.findall(r'"text":\s*"([^"]*(?:\\.[^"]*)*)"', answer)
                                        if text_matches:
                                            # Join all text blocks, but skip the first if it's the question
                                            all_text = []
                                            for i, text in enumerate(text_matches):
                                                text = text.replace('\\n', '\n').replace('\\"', '"')
                                                # Skip first block if it looks like a question
                                                if i == 0 and re.search(r'\d+\.|marks?|words?', text, re.I):
                                                    continue
                                                all_text.append(text)
                                            answer = '\n'.join(all_text) if all_text else ''
                                        else:
                                            answer = ''
                                    except:
                                        answer = ''
                                else:
                                    answer = ''
                        
                        # Final cleanup
                        answer = answer.replace('\\n', '\n').replace('\\"', '"')
                        # Remove if it still looks like JSON structure
                        if answer.startswith('{') or answer.startswith('[') or '"pages"' in answer:
                            answer = ''
                        
                        # Additional check: if answer starts with question-like text, remove it
                        # Look for patterns like "2. Evaluate..." at the start
                        question_pattern = re.compile(r'^\d+\.\s+[^\n]+(?:marks?|words?)[^\n]*\n', re.IGNORECASE)
                        if question_pattern.match(answer):
                            # Remove the question part from answer
                            answer = re.sub(r'^\d+\.\s+[^\n]+(?:marks?|words?)[^\n]*\n', '', answer, flags=re.IGNORECASE)
                    
                    # Extract full_marks - try multiple variations (prioritize EXTRACT_PROMPT format)
                    full_marks_raw = (
                        item.get('max_marks') or  # From EXTRACT_PROMPT
                        item.get('full_marks') or 
                        item.get('Full Marks') or 
                        item.get('marks') or
                        item.get('Marks') or
                        10  # Default
                    )
                    
                    # Convert to int safely
                    try:
                        if isinstance(full_marks_raw, str):
                            # Extract number from string like "10 marks" or "(10)"
                            match = re.search(r'(\d+)', full_marks_raw)
                            full_marks = int(match.group(1)) if match else 10
                        else:
                            full_marks = int(full_marks_raw)
                    except:
                        full_marks = 10
                    
                    # Clean and validate
                    question = str(question).strip()
                    answer = str(answer).strip()
                    
                    print(f"    Extracted question: '{question[:100]}...'")
                    print(f"    Extracted answer: '{answer[:100]}...'")
                    print(f"    Extracted marks: {full_marks}")
                    
                    # Validate required fields
                    if not question or not answer:
                        print(f"  Warning: Skipping item {i+1} - missing required fields")
                        print(f"    Question empty: {not question}")
                        print(f"    Answer empty: {not answer}")
                        continue
                    
                    normalized_item = {
                        'qno': i + 1,
                        'question': question,
                        'full_marks': full_marks,
                        'student_answer': answer,
                        'score': item.get('score', 0),
                        'feedback': item.get('feedback', '')
                    }
                    
                    normalized_questions.append(normalized_item)
                    print(f"  ✓ Successfully added item {i+1}")
                    
                except Exception as item_error:
                    print(f"  ✗ Error processing item {i+1}: {type(item_error).__name__}: {item_error}")
                    import traceback
                    traceback.print_exc()
                    continue
            
            print(f"Successfully extracted {len(normalized_questions)} valid questions")
            
            # Fallback: If no questions extracted, try to create one from the entire OCR text
            if len(normalized_questions) == 0:
                print("  No questions extracted, attempting fallback extraction...")
                # Try to find question patterns in the text
                # Look for numbered questions (1., 2., Q1, etc.)
                question_pattern = re.compile(r'(\d+\.?\s+[^0-9]+?)(?=\d+\.|$)', re.IGNORECASE | re.DOTALL)
                matches = question_pattern.findall(full_text[:5000])  # Check first 5000 chars
                
                if matches:
                    print(f"  Found {len(matches)} potential questions using pattern matching")
                    for i, match in enumerate(matches[:5], 1):  # Limit to 5
                        # Try to split question and answer
                        lines = match.strip().split('\n')
                        if len(lines) > 1:
                            potential_question = lines[0].strip()
                            potential_answer = '\n'.join(lines[1:]).strip()
                            
                            # Extract marks from question
                            marks_match = re.search(r'(\d+)\s*marks?', potential_question, re.IGNORECASE)
                            marks = int(marks_match.group(1)) if marks_match else 10
                            
                            if potential_question and potential_answer:
                                normalized_questions.append({
                                    'qno': i,
                                    'question': potential_question[:500],  # Limit length
                                    'full_marks': marks,
                                    'student_answer': potential_answer[:5000],  # Limit length
                                    'score': 0,
                                    'feedback': ''
                                })
                                print(f"  ✓ Created fallback question {i}")
                
                # If still no questions, create a single question with all text
                if len(normalized_questions) == 0 and full_text.strip():
                    print("  Creating single fallback question from entire text")
                    # Try to find first sentence as question
                    first_sentence = full_text.split('.')[0].strip()[:200]
                    rest_of_text = full_text[len(first_sentence):].strip()[:5000]
                    
                    normalized_questions.append({
                        'qno': 1,
                        'question': first_sentence or "Question extracted from document",
                        'full_marks': 10,
                        'student_answer': rest_of_text or full_text[:5000],
                        'score': 0,
                        'feedback': ''
                    })
                    print(f"  ✓ Created single fallback question")
            
            if len(normalized_questions) == 0:
                raise HTTPException(
                    status_code=400,
                    detail="No valid questions and answers could be extracted. Please check if the document format is correct. OCR extracted text but could not identify question-answer pairs."
                )
            
            return {"ocr_text": full_text, "questions": normalized_questions}
            
        except json.JSONDecodeError as json_error:
            print(f"JSON parsing error: {json_error}")
            print(f"Raw response: {raw_json[:500]}")
            raise HTTPException(
                status_code=500, 
                detail=f"Failed to parse extraction response. The AI may not have returned valid JSON. Error: {str(json_error)}"
            )
        except Exception as e:
            print(f"Extraction error: {e}")
            import traceback
            traceback.print_exc()
            raise HTTPException(status_code=500, detail=f"Extraction failed: {str(e)}")
            
    except HTTPException:
        raise
    except Exception as e:
        print(f"Unexpected error in extract: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Unexpected error: {str(e)}")

@app.post("/grade")
async def grade_content(
    request: GradeRequest,
    current_user: dict = Depends(get_current_user)
):
    print(f"\n=== Grade Request ===")
    print(f"Received grade request with {len(request.qa_list)} questions")
    print(f"Model: {request.model_name}")
    
    graded_results = []
    
    for idx, q in enumerate(request.qa_list, 1):
        print(f"\n  Grading question {idx}/{len(request.qa_list)}")
        prompt = f"""
        Question ({q.full_marks} marks): {q.question}
        Student Answer: {q.student_answer}
        
        {GRADE_PROMPT}
        """
        try:
            raw_res = call_llm_json_with_fallback(prompt, request.model_name)
            print(f"  Raw response length: {len(raw_res)} characters")
            
            # Clean JSON response - remove markdown code blocks if present
            if "```json" in raw_res:
                raw_res = raw_res.split("```json")[1].split("```")[0].strip()
            elif "```" in raw_res:
                raw_res = raw_res.split("```")[1].split("```")[0].strip()
            
            print(f"  Cleaned response: {raw_res[:200]}...")
            res_json = json.loads(raw_res)
            print(f"  Parsed JSON keys: {list(res_json.keys())}")
            
            # Extract score - try multiple field names
            score = (
                res_json.get("score") or 
                res_json.get("awarded_marks") or 
                res_json.get("marks") or
                0
            )
            
            # Extract feedback - try multiple field names and formats
            detailed_feedback = res_json.get("detailed_feedback", {})
            short_feedback = res_json.get("short_feedback", "")
            simple_feedback = res_json.get("feedback", "")
            
            # Build comprehensive feedback
            feedback_parts = []
            
            # Add short feedback if available (highest priority)
            if short_feedback and str(short_feedback).strip():
                feedback_parts.append(str(short_feedback).strip())
            
            # Extract from detailed_feedback if it's a dict
            if isinstance(detailed_feedback, dict) and detailed_feedback:
                strengths = detailed_feedback.get("strengths", [])
                weaknesses = detailed_feedback.get("weaknesses", [])
                improvement_actions = detailed_feedback.get("improvement_actions", [])
                
                if strengths and isinstance(strengths, list) and len(strengths) > 0:
                    strengths_text = "\n• ".join([str(s) for s in strengths[:5]])
                    feedback_parts.append(f"\n\nStrengths:\n• {strengths_text}")
                
                if weaknesses and isinstance(weaknesses, list) and len(weaknesses) > 0:
                    weaknesses_text = "\n• ".join([str(w) for w in weaknesses[:5]])
                    feedback_parts.append(f"\n\nAreas for Improvement:\n• {weaknesses_text}")
                
                if improvement_actions and isinstance(improvement_actions, list) and len(improvement_actions) > 0:
                    actions_text = "\n• ".join([str(a) for a in improvement_actions[:5]])
                    feedback_parts.append(f"\n\nRecommended Actions:\n• {actions_text}")
            
            # Fallback to simple feedback field
            if not feedback_parts and simple_feedback and str(simple_feedback).strip():
                feedback_parts.append(str(simple_feedback).strip())
            
            # Combine all feedback parts
            feedback = "".join(feedback_parts).strip()
            
            # If still no feedback, create a comprehensive one based on score
            if not feedback or feedback == "":
                percentage = (score / q.full_marks * 100) if q.full_marks > 0 else 0
                if percentage >= 80:
                    feedback = f"Excellent answer! Score: {score}/{q.full_marks}. The answer demonstrates strong understanding with good structure and relevant content. Well-articulated response covering key aspects of the question."
                elif percentage >= 60:
                    feedback = f"Good answer. Score: {score}/{q.full_marks}. The answer covers most key points but could benefit from more depth, examples, and better structure. Consider adding more specific details and analysis."
                elif percentage >= 40:
                    feedback = f"Average answer. Score: {score}/{q.full_marks}. The answer addresses the question but lacks detail and comprehensive coverage. Focus on providing more structured response with clear introduction, body, and conclusion."
                else:
                    feedback = f"Needs significant improvement. Score: {score}/{q.full_marks}. The answer is incomplete or lacks accuracy. Review the question requirements carefully and provide a more detailed, well-structured response with relevant examples and analysis."
            
            # Ensure score is within valid range
            if isinstance(score, (int, float)):
                score = max(0, min(float(score), float(q.full_marks)))
            else:
                score = 0
            
            q.score = score
            q.feedback = feedback
            print(f"  ✓ Score: {score}/{q.full_marks}")
            print(f"  ✓ Feedback: {feedback[:100]}...")
            
            graded_results.append(q)
            
        except json.JSONDecodeError as json_error:
            print(f"  ✗ JSON parsing error: {json_error}")
            print(f"  Raw response: {raw_res[:500]}")
            q.feedback = f"Error parsing grading response: {str(json_error)}. Raw response: {raw_res[:200]}"
            q.score = 0
            graded_results.append(q)
        except Exception as e:
            print(f"  ✗ Error grading: {type(e).__name__}: {e}")
            import traceback
            traceback.print_exc()
            q.feedback = f"Error grading: {str(e)}"
            q.score = 0
            graded_results.append(q)

    print(f"\n=== Grading Complete: {len(graded_results)} questions graded ===")
    
    # Save evaluation to Supabase
    try:
        total_score = sum(q.score or 0 for q in graded_results)
        total_marks = sum(q.full_marks for q in graded_results)
        
        # Get file name from request
        file_name = request.file_name or 'evaluation.pdf'
        
        evaluation_data = {
            "user_id": current_user["id"],
            "file_name": file_name,
            "questions_data": [q.model_dump() for q in graded_results],
            "total_score": float(total_score),
            "total_marks": float(total_marks)
        }
        
        supabase = get_supabase()
        result = supabase.table("evaluations").insert(evaluation_data).execute()
        
        if result.data:
            evaluation_id = result.data[0]["id"]
            print(f"  ✓ Evaluation saved to database with ID: {evaluation_id}")
            # Add evaluation_id to response
            for q in graded_results:
                q.evaluation_id = evaluation_id
        else:
            print("  ⚠ Warning: Failed to save evaluation to database")
    except Exception as e:
        print(f"  ⚠ Warning: Failed to save evaluation to database: {e}")
        import traceback
        traceback.print_exc()
        # Don't fail the request if saving fails
    
    return graded_results

# --- Evaluation History Endpoints ---

@app.get("/evaluations")
async def get_evaluations(current_user: dict = Depends(get_current_user)):
    """Get all evaluations for the current user."""
    try:
        supabase = get_supabase()
        result = supabase.table("evaluations")\
            .select("*")\
            .eq("user_id", current_user["id"])\
            .order("created_at", desc=True)\
            .execute()
        
        if result.data:
            # Return simplified evaluation list
            evaluations = []
            for eval_data in result.data:
                evaluations.append({
                    "id": eval_data["id"],
                    "file_name": eval_data["file_name"],
                    "total_score": eval_data.get("total_score", 0),
                    "total_marks": eval_data.get("total_marks", 0),
                    "created_at": eval_data.get("created_at")
                })
            return {"evaluations": evaluations}
        return {"evaluations": []}
    except Exception as e:
        print(f"Error fetching evaluations: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch evaluations: {str(e)}")

@app.get("/evaluations/{evaluation_id}")
async def get_evaluation(evaluation_id: str, current_user: dict = Depends(get_current_user)):
    """Get a specific evaluation by ID."""
    try:
        supabase = get_supabase()
        result = supabase.table("evaluations")\
            .select("*")\
            .eq("id", evaluation_id)\
            .eq("user_id", current_user["id"])\
            .execute()
        
        if not result.data or len(result.data) == 0:
            raise HTTPException(status_code=404, detail="Evaluation not found")
        
        evaluation = result.data[0]
        return {
            "id": evaluation["id"],
            "file_name": evaluation["file_name"],
            "questions_data": evaluation["questions_data"],
            "total_score": evaluation.get("total_score", 0),
            "total_marks": evaluation.get("total_marks", 0),
            "created_at": evaluation.get("created_at")
        }
    except HTTPException:
        raise
    except Exception as e:
        print(f"Error fetching evaluation: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch evaluation: {str(e)}")

@app.get("/evaluations/{evaluation_id}/scorecard")
async def get_scorecard(evaluation_id: str, current_user: dict = Depends(get_current_user)):
    """Generate and return PDF scorecard for an evaluation."""
    try:
        supabase = get_supabase()
        result = supabase.table("evaluations")\
            .select("*")\
            .eq("id", evaluation_id)\
            .eq("user_id", current_user["id"])\
            .execute()
        
        if not result.data or len(result.data) == 0:
            raise HTTPException(status_code=404, detail="Evaluation not found")
        
        evaluation = result.data[0]
        questions = evaluation.get("questions_data", [])
        total_score = evaluation.get("total_score", 0)
        total_marks = evaluation.get("total_marks", 0)
        file_name = evaluation.get("file_name", "evaluation.pdf")
        created_at = evaluation.get("created_at")
        
        # Generate PDF
        pdf_buffer = generate_scorecard_pdf(
            user_email=current_user["email"],
            file_name=file_name,
            questions=questions,
            total_score=float(total_score),
            total_marks=float(total_marks),
            created_at=created_at
        )
        
        return StreamingResponse(
            pdf_buffer,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="scorecard_{evaluation_id[:8]}.pdf"'
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        print(f"Error generating scorecard: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to generate scorecard: {str(e)}")

@app.post("/evaluations/{evaluation_id}/send-email")
async def send_evaluation_email(evaluation_id: str, current_user: dict = Depends(get_current_user)):
    """Send evaluation scorecard to user's email."""
    try:
        supabase = get_supabase()
        result = supabase.table("evaluations")\
            .select("*")\
            .eq("id", evaluation_id)\
            .eq("user_id", current_user["id"])\
            .execute()
        
        if not result.data or len(result.data) == 0:
            raise HTTPException(status_code=404, detail="Evaluation not found")
        
        evaluation = result.data[0]
        questions = evaluation.get("questions_data", [])
        total_score = evaluation.get("total_score", 0)
        total_marks = evaluation.get("total_marks", 0)
        file_name = evaluation.get("file_name", "evaluation.pdf")
        created_at = evaluation.get("created_at")
        
        # Generate PDF
        pdf_buffer = generate_scorecard_pdf(
            user_email=current_user["email"],
            file_name=file_name,
            questions=questions,
            total_score=float(total_score),
            total_marks=float(total_marks),
            created_at=created_at
        )
        
        # Send email
        await send_scorecard_email(
            to_email=current_user["email"],
            user_name=current_user["email"].split("@")[0],  # Use email prefix as name
            file_name=file_name,
            total_score=float(total_score),
            total_marks=float(total_marks),
            pdf_buffer=pdf_buffer,
            evaluation_id=evaluation_id
        )
        
        return {"message": "Scorecard sent to email successfully", "email": current_user["email"]}
        
    except HTTPException:
        raise
    except Exception as e:
        print(f"Error sending email: {e}")
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to send email: {str(e)}")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
    print("FastAPI application is starting...")
    print(f"GEMINI_API_KEY set: {bool(GEMINI_API_KEY)}")
    print(f"GROQ_API_KEY set: {bool(GROQ_API_KEY)}")
    print(f"OPENAI_API_KEY set: {bool(OPENAI_API_KEY)}")
    print("All provider clients initialized where available!")