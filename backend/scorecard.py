"""
PDF scorecard generation for evaluation results.
"""
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_JUSTIFY
from io import BytesIO
from typing import List, Dict, Any
from datetime import datetime

def generate_scorecard_pdf(
    user_email: str,
    file_name: str,
    questions: List[Dict[str, Any]],
    total_score: float,
    total_marks: float,
    created_at: str = None
) -> BytesIO:
    """
    Generate a PDF scorecard for the evaluation.
    
    Args:
        user_email: Email of the user
        file_name: Name of the evaluated file
        questions: List of question-answer items with scores and feedback
        total_score: Total score achieved
        total_marks: Total marks possible
        created_at: Timestamp of evaluation
    
    Returns:
        BytesIO buffer containing the PDF
    """
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, topMargin=0.5*inch, bottomMargin=0.5*inch)
    
    # Container for the 'Flowable' objects
    elements = []
    
    # Define styles
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'CustomTitle',
        parent=styles['Heading1'],
        fontSize=24,
        textColor=colors.HexColor('#1e40af'),
        spaceAfter=30,
        alignment=TA_CENTER,
        fontName='Helvetica-Bold'
    )
    
    heading_style = ParagraphStyle(
        'CustomHeading',
        parent=styles['Heading2'],
        fontSize=16,
        textColor=colors.HexColor('#1e40af'),
        spaceAfter=12,
        spaceBefore=12,
        fontName='Helvetica-Bold'
    )
    
    subheading_style = ParagraphStyle(
        'CustomSubHeading',
        parent=styles['Heading3'],
        fontSize=14,
        textColor=colors.HexColor('#4b5563'),
        spaceAfter=8,
        spaceBefore=8,
        fontName='Helvetica-Bold'
    )
    
    normal_style = ParagraphStyle(
        'CustomNormal',
        parent=styles['Normal'],
        fontSize=11,
        textColor=colors.HexColor('#1f2937'),
        spaceAfter=6,
        alignment=TA_JUSTIFY,
        leading=14
    )
    
    # Title
    elements.append(Paragraph("UPSC Mains Answer Evaluation Report", title_style))
    elements.append(Spacer(1, 0.2*inch))
    
    # User Information
    info_data = [
        ['Student Email:', user_email],
        ['Evaluated File:', file_name],
    ]
    
    if created_at:
        try:
            dt = datetime.fromisoformat(created_at.replace('Z', '+00:00'))
            info_data.append(['Evaluation Date:', dt.strftime('%B %d, %Y at %I:%M %p')])
        except:
            info_data.append(['Evaluation Date:', created_at])
    
    info_table = Table(info_data, colWidths=[2*inch, 4*inch])
    info_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f3f4f6')),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 11),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
    ]))
    elements.append(info_table)
    elements.append(Spacer(1, 0.3*inch))
    
    # Overall Score
    percentage = (total_score / total_marks * 100) if total_marks > 0 else 0
    score_color = colors.HexColor('#059669') if percentage >= 60 else colors.HexColor('#dc2626') if percentage < 40 else colors.HexColor('#d97706')
    
    score_data = [
        ['Total Score', f'{total_score:.2f} / {total_marks:.2f}', f'{percentage:.1f}%']
    ]
    score_table = Table(score_data, colWidths=[2.5*inch, 2.5*inch, 2*inch])
    score_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), score_color),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.white),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 16),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
        ('TOPPADDING', (0, 0), (-1, -1), 12),
    ]))
    elements.append(score_table)
    elements.append(Spacer(1, 0.4*inch))
    
    # Questions Breakdown
    elements.append(Paragraph("Question-wise Breakdown", heading_style))
    elements.append(Spacer(1, 0.1*inch))
    
    for idx, q in enumerate(questions, 1):
        qno = q.get('qno', idx)
        question_text = q.get('question', '')
        student_answer = q.get('student_answer', '')
        score = q.get('score', 0)
        full_marks = q.get('full_marks', 10)
        feedback = q.get('feedback', '')
        
        # Question header
        q_percentage = (score / full_marks * 100) if full_marks > 0 else 0
        q_score_color = colors.HexColor('#059669') if q_percentage >= 60 else colors.HexColor('#dc2626') if q_percentage < 40 else colors.HexColor('#d97706')
        
        elements.append(Paragraph(f"Question {qno}", subheading_style))
        
        # Question text
        elements.append(Paragraph(f"<b>Question:</b> {question_text[:200]}{'...' if len(question_text) > 200 else ''}", normal_style))
        elements.append(Spacer(1, 0.1*inch))
        
        # Score for this question
        q_score_data = [
            ['Score', f'{score:.2f} / {full_marks:.2f}', f'{q_percentage:.1f}%']
        ]
        q_score_table = Table(q_score_data, colWidths=[1.5*inch, 2.5*inch, 1.5*inch])
        q_score_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), q_score_color),
            ('TEXTCOLOR', (0, 0), (-1, -1), colors.white),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 12),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
        ]))
        elements.append(q_score_table)
        elements.append(Spacer(1, 0.15*inch))
        
        # Feedback
        if feedback:
            # Truncate very long feedback
            feedback_text = feedback[:1000] + '...' if len(feedback) > 1000 else feedback
            elements.append(Paragraph(f"<b>Feedback:</b>", normal_style))
            elements.append(Paragraph(feedback_text.replace('\n', '<br/>'), normal_style))
            elements.append(Spacer(1, 0.15*inch))
        
        # Add page break if not last question
        if idx < len(questions):
            elements.append(PageBreak())
    
    # Footer
    elements.append(Spacer(1, 0.3*inch))
    elements.append(Paragraph(
        "<i>This is an AI-generated evaluation report. For official assessment, please consult with qualified UPSC examiners.</i>",
        ParagraphStyle('Footer', parent=styles['Normal'], fontSize=9, textColor=colors.grey, alignment=TA_CENTER)
    ))
    
    # Build PDF
    doc.build(elements)
    buffer.seek(0)
    return buffer

