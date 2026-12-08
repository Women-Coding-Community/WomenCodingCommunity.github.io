import json
import logging
import re
import unicodedata
from zoneinfo import ZoneInfo
from typing import Optional, Union

import requests
import yaml
from bs4 import BeautifulSoup
from pydantic import BaseModel
from ics import Calendar

LUMA_ICAL_URL = "https://api.lu.ma/ics/get?entity=calendar&id=cal-4v8EWQxKVHcq5Ch"
LUMA_ICAL_FILE = "files/luma.ics"
LONDON_TIMEZONE = ZoneInfo("Europe/London")
DEFAULT_EVENT_IMAGE = "/assets/images/events/default.jpg"
COMMUNITY_HOST_NAME = "Women Coding Community"

# Banner paths
CODING_CLUB_BANNER = "/assets/images/events/event-coding-club-3.jpg"
WRITING_CLUB_BANNER = "/assets/images/events/event-writing-club.jpeg"

# ----- YAML formatting classes -----
class LiteralString(str): pass
class QuotedString(str): pass
class NoQuoteString(str): pass

def literal_string_representer(dumper, data):
    return dumper.represent_scalar('tag:yaml.org,2002:str', data, style='|')

def double_quote_representer(dumper, data):
    return dumper.represent_scalar('tag:yaml.org,2002:str', data, style='"')

def no_quote(dumper, data):
    return dumper.represent_scalar('tag:yaml.org,2002:str', data, style='')

yaml.add_representer(LiteralString, literal_string_representer)
yaml.add_representer(QuotedString, double_quote_representer)
yaml.add_representer(NoQuoteString, no_quote)


def to_literal_str(data: str) -> Union[LiteralString, str]:
    special_characters = "!@#$%^&*()-+?_=,<>/:;\\"

    if data and ("\n" in data or any(c in special_characters for c in data)):
        return LiteralString(data.rstrip() + "\n")
    return data

def to_quoted_str(data: str) -> Union[QuotedString, NoQuoteString]:
    special_characters = "!@#$%^&*()-+?_=,<>/:;\\"

    if data and ("\n" in data or any(c in special_characters for c in data)):
        return QuotedString(data)
    return NoQuoteString(data)


# ----- Models ------
class Image(BaseModel):
    path: str = DEFAULT_EVENT_IMAGE
    alt: str = "Square poster of event"

class WebLink(BaseModel):
    path: Optional[str]
    title: str = "View event"
    target: str = "_target"

class WCCEvent(BaseModel):
    title: str
    description: str
    category_style: Optional[str] = "tech-talk"
    uid: str
    category_name: Optional[str] = "Tech Talk"
    date: str
    expiration: str = ""
    host: Optional[str] = ""
    speaker: Optional[str] = ""
    time: Optional[str] = ""
    image: Optional[Image] = None
    link: Optional[WebLink] = None


# ----- Helper function to clean bold/italics markdown from a name -----
def clean_name(s):
    s = re.sub(r'[*_~`]+', '', s)
    s = s.strip()
    s = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', s)
    if '|' in s:
        s = s.split('|')[0].strip()
    return s

# ----- Gets all hosts/co-hosts/speakers and formats accordingly -------
def get_hosts_and_speakers(event_desc: str) -> tuple[str, str]:
    hosts = []
    cohosts = []
    speakers = []
    hosted_by_hosts = []

    text = event_desc.replace('\\', '')
    lines = text.splitlines()

    for line in lines:
        line = line.strip()

        host_match = re.match(r'\**Host:\**\s*(.+)', line, re.IGNORECASE)
        if host_match:
            host_name = clean_name(host_match.group(1))
            if host_name:
                hosts.append(host_name)
            continue

        cohost_match = re.match(r'\**Co-host:\**\s*(.+)', line, re.IGNORECASE)
        if cohost_match:
            cohost_name = clean_name(cohost_match.group(1))
            if cohost_name:
                cohosts.append(cohost_name)
            continue

        hosted_by_match = re.match(r'Hosted by\s+(.+)', line, re.IGNORECASE)
        if hosted_by_match:
            host_name = clean_name(hosted_by_match.group(1))
            if host_name:
                hosted_by_hosts.append(host_name)
            continue

        speaker_match = re.match(r'\**(Guest Presenter|Speaker):\**\s*(.+)', line, re.IGNORECASE)
        if speaker_match:
            speaker_name = clean_name(speaker_match.group(2))
            if speaker_name:
                speakers.append(speaker_name)
            continue

    # Only use "Hosted by" hosts if no explicit hosts or cohosts are found
    if not hosts and not cohosts:
        hosts = hosted_by_hosts

    speaker = ', '.join(speakers)
    host = ""

    if hosts and cohosts:
        host = f"{', '.join(hosts)} and {', '.join(cohosts)}"
    elif cohosts and not hosts:
        host = ', '.join(cohosts)
    else:
        host = ', '.join(hosts)

    return host, speaker

# ----- Removes all formatting, unicodes, emojis, etc from event description -----
def clean_description(text: str) -> str:
    text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
    text = re.sub(r'[*_~`]+', '', text)
    text = unicodedata.normalize('NFKD', text)
    allowed_chars = set(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "0123456789"
        " \t\n\r"
        ".,;:!?'\"-()’"
    )
    text = ''.join(ch for ch in text if ch in allowed_chars)
    return text

# ----- Truncates event description to 1st sentence only and removes WCC prefix in sentence -----
def get_formatted_event_description(event_desc: str) -> str:
    full_description = (clean_description(event_desc) or "").strip()
    first_sentence = full_description.split(".")[0].strip()
    if first_sentence:
        description = f"{first_sentence}."
    else:
        description = full_description # use full description if cannot truncate to 1st sentence only

    prefix = "Women Coding Community"
    if description.strip().startswith(prefix):
        return description.strip()[len(prefix):].lstrip()
    
    return description.strip()

# ------ Scrape a Luma event page to extract the main image URL and hosts ------
def get_image_url_from_soup(soup: BeautifulSoup) -> str:
    og_image = soup.find("meta", property="og:image")
    if og_image and og_image.get("content"):
        return og_image["content"]

    img_tag = soup.find("img")
    if img_tag and img_tag.get("src"):
        return img_tag["src"]

    return DEFAULT_EVENT_IMAGE


def get_luma_hosts_from_soup(soup: BeautifulSoup) -> list[str]:
    """Reads the full host list from the Luma page's Next.js data, without the community itself."""
    script = soup.find("script", id="__NEXT_DATA__")
    if not script or not script.string:
        return []

    try:
        data = json.loads(script.string)
        hosts = data["props"]["pageProps"]["initialData"]["data"]["hosts"]
    except (ValueError, KeyError, TypeError):
        return []

    if not isinstance(hosts, list):
        return []

    names = []
    for host in hosts:
        name = (host.get("name") or "").strip() if isinstance(host, dict) else ""
        if name and name.lower() != COMMUNITY_HOST_NAME.lower() and name not in names:
            names.append(name)
    return names


def get_event_page_details(url: str) -> tuple[str, list[str]]:
    """Fetches a Luma event page once and returns its image URL and host names."""
    if not url:
        return DEFAULT_EVENT_IMAGE, []

    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
    except requests.RequestException as error:
        logging.warning("Could not retrieve event page %s: %s", url, error)
        return DEFAULT_EVENT_IMAGE, []

    soup = BeautifulSoup(response.content, "html.parser")
    return get_image_url_from_soup(soup), get_luma_hosts_from_soup(soup)


def get_event_image_url(url: str) -> str:
    return get_event_page_details(url)[0]


def split_luma_hosts(names: list[str]) -> tuple[str, str]:
    """One person is the host; with two or more, the last person is the speaker and the others host."""
    if not names:
        return "", ""
    if len(names) == 1:
        return names[0], ""
    return ", ".join(names[:-1]), names[-1]


def resolve_hosts_and_speakers(event_desc: str, luma_hosts: list[str]) -> tuple[str, str]:
    """Explicit Host/Co-host/Speaker lines win; otherwise the Luma page hosts; otherwise the iCal "Hosted by" line."""
    without_hosted_by = re.sub(r"(?im)^\s*Hosted by\s+.+$", "", event_desc or "")
    host, speaker = get_hosts_and_speakers(without_hosted_by)
    if host or speaker:
        return host, speaker
    if luma_hosts:
        return split_luma_hosts(luma_hosts)
    return get_hosts_and_speakers(event_desc or "")


# --- Main logic using a downloaded Luma iCal feed ---
def get_upcoming_events_from_ical_file(ical_path: str) -> list[WCCEvent]:
    with open(ical_path, "r", encoding="utf-8") as f:
        calendar = Calendar(f.read())

    upcoming_events: list[WCCEvent] = []

    for event in calendar.events:
        title = event.name
        date_obj = event.begin.datetime
        if date_obj.tzinfo is None:
            date_obj = date_obj.replace(tzinfo=LONDON_TIMEZONE)
        date_obj = date_obj.astimezone(LONDON_TIMEZONE)
        expiration = date_obj.strftime("%Y%m%d")
        date = date_obj.strftime("%a, %b %d, %Y").upper()
        time = date_obj.strftime("%I:%M %p %Z")
        uid = event.uid

        full_description = (event.description or "").strip()
        url_match = re.search(r"https?://(?:www\.)?luma\.com/\S+", full_description)
        url = event.url or (url_match.group(0).rstrip(r"\.,;") if url_match else "")

        description_source = re.sub(
            r"(?im)^Get up-to-date information at:\s*https?://\S+\s*$",
            "",
            full_description,
        )
        description_source = re.sub(
            r"(?ims)^Address:\s*.*?(?=^Hosted by\b|\Z)",
            "",
            description_source,
        ).strip()
        description_source = re.sub(r"(?im)^Hosted by\s+.+$", "", description_source).strip()
        description = get_formatted_event_description(description_source)
        if not description:
            description = f"Join us for {title}."
        image_url, luma_hosts = get_event_page_details(url)
        host, speaker = resolve_hosts_and_speakers(full_description, luma_hosts)

        # Categorize event type
        category_style = "tech-talk"
        category_name = "Tech Talk"
        event_text = f"{title} {description}".lower()
        if "coding club" in event_text:
            category_style = "coding-club"
            category_name = "Coding Club"
        elif "writing club" in event_text:
            category_style = "writing-club"
            category_name = "Writing Club"
        elif "book club" in event_text:
            category_style = "book-club"
            category_name = "Book Club"
        elif "career club" in event_text:
            category_style = "career-club"
            category_name = "Career Club"
        elif "career talk" in event_text:
            category_style = "career-talk"
            category_name = "Career Talk"

        upcoming_events.append(
            WCCEvent(
                title=title,
                description=description.replace("\n", " "),
                category_style=category_style,
                category_name=category_name,
                date=date,
                time=time,
                expiration=expiration,
                host=host,
                speaker=speaker,
                image=Image(path=image_url, alt="WCC event image"),
                link=WebLink(path=url),
                uid=uid,
            )
        )
    return upcoming_events

# --- Processing and output ---
def build_event_uid_from_title_and_date(title: str, date: str) -> str:
    # This is only necessary for existing events that were missing UIDs.
    normalized_title = "_".join((title or "").split()).replace(",", "").replace("&", "").lower()
    normalized_date = "_".join((date or "").split()).replace(",", "").lower()
    return f"{normalized_title}_{normalized_date}"


def add_missing_uid_fields_for_past_events(events: list[dict]) -> list[dict]:
    for event in events:
        if not event.get("uid"):
            event["uid"] = build_event_uid_from_title_and_date(event.get("title", ""), event.get("expiration", event.get("date", "")))
    return events

def process_event_data(event: dict) -> dict:
    event["title"] = to_literal_str(event["title"])
    event["description"] = to_literal_str(event["description"])
    event["expiration"] = QuotedString(event["expiration"])
    event["uid"] = to_quoted_str(event["uid"])
    event["host"] = QuotedString(event.get("host", ""))
    event["speaker"] = QuotedString(event.get("speaker", ""))
        
    if event.get("image"):
        event["image"]["path"] = to_quoted_str(event["image"]["path"])
        event["image"]["alt"] = to_quoted_str(event["image"]["alt"])
    if event.get("link") and event["link"].get("title"):
        event["link"]["title"] = to_quoted_str(event["link"]["title"])
    return event

# --- Get existing events in yml file ----
def load_existing_events_from_file(file_path):
    try:
        with open(file_path, "r") as file:
            events = yaml.safe_load(file) or []
            return add_missing_uid_fields_for_past_events(events)
    except FileNotFoundError:
        return []
    except (IOError, yaml.YAMLError) as e:
        logging.error(f"Error reading file '{file_path}': {e}")
        return []

# ---- Appends specified data to yml file -----
def append_events_to_yaml_file(file_path, data):
    try:
        with open(file_path, "a") as file:
            for yaml_obj in data:
                file.write("\n")
                file.write(yaml.dump([yaml_obj], sort_keys=False, width=2000))
    except (IOError, yaml.YAMLError) as e:
        logging.error(f"Error appending new events to file '{file_path}': {e}")
        raise

def get_event_key(event: Union[WCCEvent, dict]) -> str:
    if isinstance(event, dict):
        return event.get("uid") or build_event_uid_from_title_and_date(event.get("title", ""), event.get("date", ""))
    return event.uid

def add_upcoming_events_to_existing_events(upcoming_events: list[WCCEvent], existing_events: list[dict]) -> list[dict]:
    """Merges upcoming events with existing events, removes duplicates based on UID, and sorts by expiration date (upcoming events first)."""
    from datetime import datetime

    # Merge all events by UID (upcoming overwrites existing)
    all_events_dict = {get_event_key(event): event for event in existing_events}
    for future_event in upcoming_events:
        event_key = get_event_key(future_event)
        all_events_dict[event_key] = future_event.model_dump()

    all_events = list(all_events_dict.values())

    # Split into past and future events based on expiration - note that some existing_events might be in the future
    today = datetime.now().strftime("%Y%m%d")
    def is_future(event):
        exp = event.get("expiration", "") if isinstance(event, dict) else getattr(event, "expiration", "")
        return exp >= today

    past_events = [e for e in all_events if not is_future(e)]
    future_events = [e for e in all_events if is_future(e)]

    # Sort both past and future events by expiration date
    past_events_sorted = sorted(past_events, key=lambda e: e.get("expiration", "") if isinstance(e, dict) else getattr(e, "expiration", ""))
    future_events_sorted = sorted(future_events, key=lambda e: e.get("expiration", "") if isinstance(e, dict) else getattr(e, "expiration", ""))

    # Concatenate sorted past + sorted future
    return past_events_sorted + future_events_sorted

def write_all_events_to_yaml_file(file_path, all_events: list[dict]):
    try:
        with open(file_path, "w") as file:
            for event in all_events:
                file.write("\n")
                file.write(yaml.dump([process_event_data(event)], sort_keys=False, width=2000))
    except (IOError, yaml.YAMLError) as e:
        logging.error(f"Error writing events to file '{file_path}': {e}")
        raise

# --- Script Start ---
def fetch_events():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

    ical_file_path = LUMA_ICAL_FILE
    yml_file_path = "../_data/events.yml"

    logging.info("Params: Luma iCal file: %s yml: %s", ical_file_path, yml_file_path)
    upcoming_events = get_upcoming_events_from_ical_file(ical_file_path)
    existing_events = load_existing_events_from_file(yml_file_path)
    all_events = add_upcoming_events_to_existing_events(upcoming_events, existing_events)

    write_all_events_to_yaml_file(yml_file_path, all_events)

if __name__ == "__main__":
    fetch_events()
