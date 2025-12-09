"""
Email service for sending scorecards.
"""
import os
import aiosmtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from io import BytesIO
from dotenv import load_dotenv

load_dotenv()

# SMTP Configuration
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD")
SMTP_FROM_EMAIL = os.getenv("SMTP_FROM_EMAIL", SMTP_USER)

async def send_scorecard_email(
    to_email: str,
    user_name: str,
    file_name: str,
    total_score: float,
    total_marks: float,
    pdf_buffer: BytesIO,
    evaluation_id: str
) -> bool:
    """
    Send scorecard PDF via email.
    
    Args:
        to_email: Recipient email address
        user_name: Name of the user (can be email if name not available)
        file_name: Name of the evaluated file
        total_score: Total score achieved
        total_marks: Total marks possible
        pdf_buffer: BytesIO buffer containing the PDF
        evaluation_id: ID of the evaluation
    
    Returns:
        True if email sent successfully, False otherwise
    """
    if not SMTP_USER or not SMTP_PASSWORD:
        raise Exception("SMTP credentials not configured. Please set SMTP_USER and SMTP_PASSWORD in .env")
    
    try:
        # Create message
        message = MIMEMultipart()
        message["From"] = SMTP_FROM_EMAIL
        message["To"] = to_email
        message["Subject"] = f"UPSC Mains Evaluation Report - {file_name}"
        
        # Calculate percentage
        percentage = (total_score / total_marks * 100) if total_marks > 0 else 0
        
        # Email body
        body = f"""
Dear {user_name or to_email},

Thank you for using the UPSC Mains Answer Grader.

Your evaluation report for "{file_name}" is ready.

Overall Score: {total_score:.2f} / {total_marks:.2f} ({percentage:.1f}%)

Please find your detailed scorecard attached to this email.

The scorecard includes:
- Overall performance summary
- Question-wise breakdown
- Detailed feedback for each answer
- Areas for improvement

Best of luck with your UPSC preparation!

---
This is an automated email from UPSC Mains Grader.
For any queries, please contact the support team.
"""
        
        message.attach(MIMEText(body, "plain"))
        
        # Attach PDF
        pdf_buffer.seek(0)
        attachment = MIMEBase("application", "octet-stream")
        attachment.set_payload(pdf_buffer.read())
        encoders.encode_base64(attachment)
        attachment.add_header(
            "Content-Disposition",
            f'attachment; filename= "scorecard_{evaluation_id[:8]}.pdf"'
        )
        message.attach(attachment)
        
        # Send email
        await aiosmtplib.send(
            message,
            hostname=SMTP_HOST,
            port=SMTP_PORT,
            username=SMTP_USER,
            password=SMTP_PASSWORD,
            use_tls=True,
        )
        
        print(f"  ✓ Scorecard email sent to {to_email}")
        return True
        
    except Exception as e:
        print(f"  ✗ Failed to send email: {e}")
        import traceback
        traceback.print_exc()
        raise Exception(f"Failed to send email: {str(e)}")

