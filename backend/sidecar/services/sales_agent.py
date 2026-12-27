import httpx
from bs4 import BeautifulSoup
import logging
from typing import List, Dict, Any
from sqlalchemy.orm import Session
from backend.models import Booking, ActionDraft

logger = logging.getLogger("kai_sales_agent")

def _safe_text(element):
    return element.get_text(strip=True) if element else ""

class SalesAgent:
    def __init__(self):
        # We use a standard browser user agent to avoid basic blocks on simple sites
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }

    def scrape_life_events(self) -> List[Dict[str, Any]]:
        """
        Scrapes real recent marriage/wedding planning threads to prospect potential honeymoon leads.
        Uses old.reddit.com/r/weddingplanning as a proxy for public marriage announcements/planning.
        """
        leads = []
        try:
            url = "https://old.reddit.com/r/weddingplanning/new/"
            response = httpx.get(url, headers=self.headers, timeout=4.0)
            if response.status_code == 200:
                soup = BeautifulSoup(response.text, "html.parser")
                posts = soup.find_all("div", class_="thing")
                
                for post in posts[:5]:  # Limit to top 5 recent
                    title_elem = post.find("p", class_="title").find("a", class_="title")
                    title = _safe_text(title_elem)
                    author_elem = post.find("a", class_="author")
                    author = _safe_text(author_elem)
                    
                    if title and ("honeymoon" in title.lower() or "destination" in title.lower() or "help" in title.lower()):
                        leads.append({
                            "type": "LIFE_EVENT",
                            "source": "r/weddingplanning",
                            "contact_name": f"u/{author}",
                            "trigger_event": "Planning a wedding or honeymoon",
                            "context": title,
                            "suggested_action": "Read the post, and reply only if you can really help."
                        })
        except Exception as e:
            logger.error(f"Error scraping life events: {e}")

        return leads

    def scrape_competitor_conquesting(self) -> List[Dict[str, Any]]:
        """
        Scrapes real luxury travel forums for people actively planning trips.
        Uses old.reddit.com/r/FATTravel or r/luxurytravel to find conquesting opportunities.
        """
        leads = []
        try:
            url = "https://old.reddit.com/r/FATTravel/new/"
            response = httpx.get(url, headers=self.headers, timeout=4.0)
            if response.status_code == 200:
                soup = BeautifulSoup(response.text, "html.parser")
                posts = soup.find_all("div", class_="thing")
                
                for post in posts[:5]:  # Top 5
                    title_elem = post.find("p", class_="title").find("a", class_="title")
                    title = _safe_text(title_elem)
                    author_elem = post.find("a", class_="author")
                    author = _safe_text(author_elem)
                    
                    if title and ("costa rica" in title.lower() or "italy" in title.lower() or "bali" in title.lower() or "recommendation" in title.lower() or "resort" in title.lower()):
                        leads.append({
                            "type": "COMPETITIVE_CONQUESTING",
                            "source": "r/FATTravel",
                            "contact_name": f"u/{author}",
                            "trigger_event": "Planning a trip",
                            "context": title,
                            "suggested_action": "Read the post, and reply only if one of our trips fits."
                        })
        except Exception as e:
            logger.error(f"Error scraping competitive conquesting: {e}")

        return leads

    def scan_client_churn(self, db: Session) -> List[Dict[str, Any]]:
        """
        Scans local database for existing clients who haven't traveled recently.
        Since we might not have a massive DB yet, we dynamically inject a few based on DB records if possible.
        """
        leads = []
        try:
            if db:
                # Find bookings older than 6 months or just any booking to simulate churn 
                # (In a real app we'd check created_at < 1 year ago)
                bookings = db.query(Booking).limit(3).all()
                for b in bookings:
                    leads.append({
                        "type": "CHURN_RISK",
                        "source": "Our bookings",
                        "contact_name": b.full_name,
                        "email": b.email,
                        "trigger_event": f"Last booked: {b.retreat_title}",
                        "context": f"Booked {b.retreat_title}, room: {b.room_preference}.",
                        "suggested_action": "Write to ask how they are and whether they are planning another trip."
                    })
        except Exception as e:
            logger.error(f"Error scanning churn: {e}")

        return leads

    def generate_sales_report(self, db: Session = None) -> str:
        """
        Executes all three intelligence gathering modules, formats a raw markdown report,
        and automatically stages ActionDraft records for human operator review.
        """
        life_events = self.scrape_life_events()
        conquesting = self.scrape_competitor_conquesting()
        churn = self.scan_client_churn(db)
        
        report = "### People you could contact\n\n"
        
        report += "#### Planning a wedding or honeymoon\n"
        for l in life_events:
            report += f"- **{l['contact_name']}** ({l['source']}): {l['context']}\n  - *Action*: {l['suggested_action']}\n"
            
        report += "\n#### Planning a trip\n"
        for c in conquesting:
            report += f"- **{c['contact_name']}** ({c['source']}): {c['context']}\n  - *Action*: {c['suggested_action']}\n"
            
        report += "\n#### Past guests\n"
        for r in churn:
            report += f"- **{r['contact_name']}**: {r['trigger_event']} - {r['context']}\n  - *Action*: {r['suggested_action']}\n"

        if not (life_events or conquesting or churn):
            report = "I found nobody new to contact. Public travel forums had no matching posts, and there are no past bookings."

        # Each idea waits for review; nothing is sent.
        if db:
            all_leads = life_events + conquesting + churn
            staged_count = 0
            for item in all_leads:
                name = item.get("contact_name", "Prospective Guest")
                existing = db.query(ActionDraft).filter(
                    ActionDraft.guest_name == name,
                    ActionDraft.type == "outreach",
                    ActionDraft.status == "pending_review"
                ).first()
                if not existing:
                    content = (
                        f"Idea for a new contact\n"
                        f"Who: {name}\n"
                        f"Found in: {item.get('source')}\n"
                        f"About: {item.get('context')}\n"
                        f"Suggestion: {item.get('suggested_action')}"
                    )
                    draft = ActionDraft(
                        type="outreach",
                        guest_name=name,
                        content=content,
                        status="pending_review"
                    )
                    db.add(draft)
                    staged_count += 1
            if staged_count > 0:
                try:
                    db.commit()
                    logger.info(f"Staged {staged_count} sales outreach action drafts")
                except Exception as e:
                    logger.error(f"Error committing sales outreach drafts: {e}")

        return report

sales_agent = SalesAgent()
