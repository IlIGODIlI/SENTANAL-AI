import tempfile
from pathlib import Path

from rapidfuzz import fuzz, utils
from sqlalchemy.orm import Session
from fastapi import HTTPException
from PIL import Image

from database.models import FIR
from backend.auth.models import CurrentUser
from app.services.ocr_service import ocr_service
from app.services.gemini_service import gemini_service
from backend.crime_pattern.ocr.extractor import DocumentTextExtractor
from utils.logger import logger

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OCR_ROOTS = [PROJECT_ROOT / "datasets", PROJECT_ROOT / "data"]
document_text_extractor = DocumentTextExtractor()


class AIService:
    """Service layer coordinating AI Integration APIs (OCR, Assistant, Reports)."""

    def perform_ocr(self, file_path: str) -> str:
        """Extract text from an image. Fallback to Gemini OCR if Tesseract is not installed."""
        path = Path(file_path)
        path = (path if path.is_absolute() else PROJECT_ROOT / path).resolve()
        # The path comes from the client. Without this check it could read any file on the server.
        if not any(path.is_relative_to(root) for root in OCR_ROOTS) or not path.is_file():
            raise HTTPException(status_code=404, detail="Image not found.")
        return self._read_image(str(path))

    def perform_ocr_on_upload(self, filename: str, content: bytes) -> str:
        """Extract text from an uploaded image, PDF or text file."""
        suffix = Path(filename).suffix.lower()
        if suffix in {".pdf", ".txt"}:
            return document_text_extractor.extract(filename, content)
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / f"upload{suffix}"
            image.write_bytes(content)
            return self._read_image(str(image))

    def _read_image(self, file_path: str) -> str:
        try:
            # 1. Attempt pytesseract extraction
            text = ocr_service.extract_text(file_path)
            if not text.strip():
                raise ValueError("Tesseract is not installed or found no text")
            return text
        except Exception as pytess_error:
            # 2. Multimodal LLM Fallback (Gemini API)
            try:
                prompt = (
                    "Perform OCR on this image. Extract and return all the text content found "
                    "in the image. Return only the extracted text without any extra headers, "
                    "notes, or commentary."
                )
                with Image.open(file_path) as img:
                    response = gemini_service.client.models.generate_content(
                        model=gemini_service.model,
                        contents=[img, prompt]
                    )
                if response and response.text:
                    return response.text.strip()
                raise ValueError("Empty response received from Gemini model.")
            except Exception as gemini_error:
                logger.warning("OCR failed. Tesseract: {}. Gemini: {}", pytess_error, gemini_error)
                raise HTTPException(
                    status_code=503, detail="The text could not be read. Please type it in or try again."
                ) from gemini_error

    def ask_assistant(self, db: Session, user: CurrentUser, question: str) -> str:
        """Consult Sentinel AI assistant, loaded with database case contexts."""
        # Query scoped cases to populate local knowledge context for the LLM
        from backend.core.service import core_service
        firs = core_service.get_firs(db, user)

        context = "Below is a summary of active cases in your jurisdiction that you have permission to view:\n"
        if firs:
            for f in firs[:15]:  # limit context records
                context += (
                    f"- FIR Number: {f.fir_number}, Status: {f.status or 'Registered'}, "
                    f"Severity: {f.severity or 'Medium'}, Complainant: {f.complainant_name}, "
                    f"Details: {f.complaint_details or 'No details'}\n"
                )
        else:
            context += "No active cases found in your jurisdiction.\n"

        system_prompt = f"""You are Sentinel AI, an expert criminal intelligence analyst and assistant.
You have secure access to a scoped segment of case files. Use the context details provided below to answer the user's questions about ongoing investigations, crime trends, or operations.

Geographic Scoped Case Context:
{context}

Guidelines:
1. Base your reasoning on the provided Case Context first.
2. If the user's question asks about details not available in the context (like a specific case not listed), state that you cannot access it, or answer using general domain knowledge while clearly stating that limitation.
3. Maintain professional, objective law enforcement tone. Do not leak internal system details.

User Question: {question}
"""
        try:
            return gemini_service.ask(system_prompt)
        except Exception as e:
            logger.warning("AI Assistant query failed: {}", e)
            raise HTTPException(status_code=503, detail="The AI service is unavailable. Please try again.") from e

    def generate_report(self, db: Session, user: CurrentUser, fir_id: str) -> str:
        """Retrieve case segment and prompt Gemini to generate a professional Investigative Brief."""
        from backend.core.service import core_service
        fir = core_service.get_fir_by_id(db, user, fir_id)

        crimes = fir.crimes
        officer = fir.investigating_officer
        
        # Build set of suspects and evidence
        suspects_set = set()
        evidence_set = set()
        for crime in crimes:
            for cs in crime.suspects:
                if cs.suspect:
                    suspects_set.add(cs.suspect)
            for ce in crime.evidence_items:
                if ce.evidence:
                    evidence_set.add(ce.evidence)

        # Build structured case data representation
        case_data = f"""CASE INVESTIGATION SUMMARY
===================================
FIR Number: {fir.fir_number}
Registration Date: {fir.fir_date}
Current Status: {fir.status or 'Registered'}
Severity Level: {fir.severity or 'Medium'}
Complainant: {fir.complainant_name}
Incident Details: {fir.complaint_details or 'None provided'}

INVESTIGATING OFFICER:
Name: {officer.full_name if officer else 'Unassigned'}
Rank: {officer.rank if officer else 'N/A'}
Badge: {officer.badge_number if officer else 'N/A'}

OFFENSE RECORD:
"""
        for c in crimes:
            case_data += (
                f"- Category: {c.category.category_name}, Description: {c.crime_description or 'No desc'}, "
                f"Modus Operandi: {c.modus_operandi or 'Unknown'}\n"
            )

        case_data += "\nSUSPECT PROFILES:\n"
        if suspects_set:
            for s in suspects_set:
                case_data += f"- {s.full_name} (Gender: {s.gender or 'N/A'}, Status: {s.status or 'Under Investigation'})\n"
        else:
            case_data += "No suspects identified yet.\n"

        case_data += "\nEVIDENCE REGISTRY:\n"
        if evidence_set:
            for e in evidence_set:
                case_data += f"- Type: {e.evidence_type} ({e.evidence_subtype or 'General'}), Description: {e.description or 'No desc'}, Storage: {e.storage_location or 'Locker'}\n"
        else:
            case_data += "No evidence recorded.\n"

        prompt = f"""You are a senior detective compiling a formal, structured Case Brief & Investigative Summary Report.
Synthesize the database records provided below into a professional, cohesive investigative summary report.

Structure your report into the following sections:
1. Executive Summary & Case Status
2. Complainant Allegations & Incident Description
3. Offense Breakdown & Modus Operandi Analysis
4. Suspect Profiles & Network Intelligence
5. Evidence Chain of Custody & Physical Assets
6. Recommended Next Steps (Investigative & Legal Actions)

Source Database Records:
{case_data}
"""
        try:
            return gemini_service.ask(prompt)
        except Exception as e:
            logger.warning("AI Report generation failed: {}", e)
            raise HTTPException(status_code=503, detail="The AI service is unavailable. Please try again.") from e

    def analyze_digital_evidence(self, db: Session, user: CurrentUser, evidence_id: str) -> str:
        """Ask the model for a report on one piece of evidence the user may view."""
        from backend.core.service import core_service
        evidence = core_service.get_evidence_by_id(db, user, evidence_id)

        prompt = (
            f"Analyze the following digital evidence metadata and provide a structured intelligence report "
            f"highlighting potential links, anomalous activities, and geospatial correlations.\n"
            f"Evidence Type: {evidence.evidence_type}\nDescription: {evidence.description}"
        )
        try:
            return gemini_service.ask(prompt)
        except Exception as e:
            # "Nothing found" would be a false statement about evidence that was never analyzed
            logger.warning("Digital evidence analysis failed: {}", e)
            raise HTTPException(status_code=503, detail="The analysis could not be run. Please try again.") from e

    def voice_search(self, db: Session, user: CurrentUser, audio_base64: str) -> dict:
        """Not built yet. The web app transcribes speech in the browser and uses /analytics/search."""
        raise HTTPException(status_code=501, detail="Server-side voice transcription is not available.")

    def pattern_similarity(self, db: Session, user: CurrentUser, fir_id: str) -> list:
        """Rank other cases in the same district by how similar their written details are.

        This compares wording only. It is a lead to check, not evidence of a link.
        """
        from backend.core.service import core_service
        target_fir = core_service.get_fir_by_id(db, user, fir_id)

        def text_of(fir: FIR) -> str:
            parts = [fir.complaint_details or ""]
            for crime in fir.crimes:
                parts += [crime.modus_operandi or "", crime.crime_description or ""]
            return " ".join(parts).strip()

        target = text_of(target_fir)
        if not target:
            return []
        others = db.query(FIR).filter(FIR.district_id == target_fir.district_id, FIR.fir_id != fir_id).all()
        scored = [(fuzz.token_set_ratio(target, text_of(fir), processor=utils.default_process) / 100, fir) for fir in others]
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {"fir_number": fir.fir_number, "similarity_score": round(score, 2), "reason": "Similar case description."}
            for score, fir in scored[:5] if score >= 0.4
        ]


ai_service = AIService()
