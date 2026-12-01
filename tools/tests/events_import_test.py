import tempfile
import os
import pytest
import yaml
from unittest import mock
import requests
from tools.events_import import (
    WebLink,
    add_missing_uid_fields_for_past_events,
    build_event_uid_from_title_and_date,
    clean_name,
    get_hosts_and_speakers,
    clean_description,
    get_formatted_event_description,
    get_event_image_url,
    get_upcoming_events_from_ical_file,
    to_literal_str,
    to_quoted_str,
    get_event_key,
    LiteralString,
    QuotedString,
    NoQuoteString,
    WCCEvent,
    Image,
    load_existing_events_from_file,
    process_event_data,
    add_upcoming_events_to_existing_events,
)

def test_clean_name_variants():
    assert clean_name('**Alice**') == 'Alice'
    assert clean_name('_Alice_') == 'Alice'
    assert clean_name('[Alice](https://x.com)') == 'Alice'
    assert clean_name('Alice | Other') == 'Alice'
    assert clean_name('  Alice  ') == 'Alice'

def test_get_hosts_and_speakers_variants():
    text = """Host: Alice
    Co-host: Bob
    Speaker: Dr. Jane Doe"""
    host, speaker = get_hosts_and_speakers(text)
    assert 'Alice' in host and 'Bob' in host
    assert 'Dr. Jane Doe' in speaker

def test_get_hosts_and_speakers_empty():
    host, speaker = get_hosts_and_speakers('')
    assert host == '' and speaker == ''

def test_get_hosts_and_speakers_prefers_event_body_hosts():
    text = """Host: Alice
Co-host: Bob
Hosted by Women Coding Community & others"""
    host, _ = get_hosts_and_speakers(text)
    assert host == 'Alice and Bob'

def test_clean_description_removes_formatting():
    text = '**Bold** [link](https://x.com) café 😀'
    result = clean_description(text)
    assert '**' not in result
    assert 'https' not in result
    assert 'cafe' in result
    assert '😀' not in result

def test_get_formatted_event_description_variants():
    desc1 = 'This is first. This is second.'
    desc2 = 'Women Coding Community presents event.'
    desc3 = 'Single sentence'
    assert get_formatted_event_description(desc1) == 'This is first.'
    assert 'Women Coding Community' not in get_formatted_event_description(desc2)
    assert get_formatted_event_description(desc3).endswith('.')

def test_get_event_image_url_with_og_image(monkeypatch):
    mock_html = '''<html>
        <head>
            <meta property="og:image" content="https://example.com/event-image.jpg">
        </head>
    </html>'''
    mock_response = mock.Mock()
    mock_response.content = mock_html.encode()
    monkeypatch.setattr(requests, "get", mock.Mock(return_value=mock_response))
    
    url = get_event_image_url("https://meetup.com/event/123")
    assert url == "https://example.com/event-image.jpg"

def test_get_event_image_url_fallback_to_img_tag(monkeypatch):
    mock_html = '''<html>
        <body>
            <img src="https://example.com/fallback.jpg" alt="Event">
        </body>
    </html>'''
    mock_response = mock.Mock()
    mock_response.content = mock_html.encode()
    monkeypatch.setattr(requests, "get", mock.Mock(return_value=mock_response))
    
    url = get_event_image_url("https://meetup.com/event/456")
    assert url == "https://example.com/fallback.jpg"

def test_get_upcoming_events_from_ical_file(tmp_path, monkeypatch):
    ical_content = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Luma//WCC events//EN
BEGIN:VEVENT
DTSTART:20270125T190000Z
DTEND:20270125T200000Z
ORGANIZER;CN=Women Coding Community:MAILTO:calendar-invite@lu.ma
UID:evt-test@events.lu.ma
SUMMARY:Book Club: AI
DESCRIPTION:Get up-to-date information at: https://luma.com/example\\n\\nHosted by Women Coding Community & others
LOCATION:Google Meet
END:VEVENT
END:VCALENDAR
"""
    ical_path = tmp_path / "luma.ics"
    ical_path.write_text(ical_content, encoding="utf-8")
    monkeypatch.setattr("tools.events_import.get_event_image_url", lambda url: "/event.jpg")

    events = get_upcoming_events_from_ical_file(str(ical_path))

    assert len(events) == 1
    event = events[0]
    assert event.title == "Book Club: AI"
    assert event.date == "MON, JAN 25, 2027"
    assert event.time == "07:00 PM GMT"
    assert event.expiration == "20270125"
    assert event.uid == "evt-test@events.lu.ma"
    assert event.host == "Women Coding Community & others"
    assert event.description == "Join us for Book Club: AI."
    assert event.link.path == "https://luma.com/example"
    assert event.link.title == "View event"
    assert event.category_style == "book-club"
    assert event.image.path == "/event.jpg"

def test_to_literal_and_quoted_str():
    assert isinstance(to_literal_str('Line 1\nLine 2'), LiteralString)
    assert isinstance(to_literal_str('Simple text'), str)
    assert isinstance(to_quoted_str('Hello!'), QuotedString)
    assert isinstance(to_quoted_str('Simple'), NoQuoteString)

def test_build_event_uid_formats_title_and_date():
    uid = build_event_uid_from_title_and_date(' Writing Club with Women Coding Community\n', 'THU, JUN 13, 2024')
    assert uid == 'writing_club_with_women_coding_community_thu_jun_13_2024'

def test_add_missing_uid_fields_backfills_only_missing_uids():
    events = [
        {'title': 'Event A', 'date': 'JAN 1, 2025'},
        {'title': 'Event B', 'date': 'JAN 2, 2025', 'uid': 'existing-uid'}
    ]
    updated = add_missing_uid_fields_for_past_events(events)
    assert updated[0]['uid'] == 'event_a_jan_1_2025'
    assert updated[1]['uid'] == 'existing-uid'

def test_no_new_events_are_added_if_all_events_exist():
    existing_events = [{'title': 'Talk', 'date': 'JAN 1, 2025', 'uid': 'talk-jan-1-2025', 'description': ''}]
    existing_keys = [get_event_key(event) for event in existing_events]
    new_event = WCCEvent(title='Talk (date updated)', date='JAN 2, 2025', uid='talk-jan-1-2025', description='')
    new_key = get_event_key(new_event)
    assert new_key in existing_keys

def test_add_upcoming_events_to_existing_events_removes_duplicates_even_with_changed_title():
    existing = [{'title': 'Talk', 'date': 'JAN 1, 2025', 'uid': 'event-1', 'description': ''}]
    upcoming = [
        WCCEvent(title='Talk (updated)', date='JAN 2, 2025', uid='event-1', description=''),
        WCCEvent(title='Workshop', date='JAN 2, 2025', uid='event-2', description=''),
        WCCEvent(title='Panel', date='JAN 3, 2025', uid='event-3', description='')
    ]
    all_events = add_upcoming_events_to_existing_events(upcoming, existing)
    assert len(all_events) == 3
    assert([event['uid'] for event in all_events]==['event-1', 'event-2', 'event-3'])

def test_get_added_events_with_empty_existing():
    existing = []
    upcoming = [WCCEvent(title='Talk', date='JAN 1, 2025', expiration='20250101', uid='event-1', description='')]
    all_events = add_upcoming_events_to_existing_events(upcoming, existing)
    assert len(all_events) == 1
    assert all_events[0]['uid'] == 'event-1'

def test_get_added_events_with_empty_upcoming():
    existing = [{'title': 'Talk', 'date': 'JAN 1, 2025', 'expiration': '20250101', 'uid': 'event-1', 'description': ''}]
    upcoming = []
    all_events = add_upcoming_events_to_existing_events(upcoming, existing)
    assert len(all_events) == 1
    assert all_events[0]['uid'] == 'event-1'

def test_load_existing_events_from_file(tmp_path):
    events = [{'title': 'E1', 'date': 'D1'}]
    path = tmp_path / 'data.yml'
    with open(path, 'w') as f:
        yaml.dump(events, f)
    loaded = load_existing_events_from_file(path)
    assert loaded[0]['title'] == 'E1'

def test_load_existing_events_handles_missing_file():
    result = load_existing_events_from_file('/no/such/file.yml')
    assert result == []

def test_process_event_data_fields():
    event = {
        'uid': 'event-123',
        'title': 'Event\nTitle',
        'description': 'Desc\nline',
        'date': 'JAN 1, 2025',
        'expiration': '20250101',
        'host': 'Host',
        'speaker': 'Speaker',
        'image': {'path': 'https://img', 'alt': 'Alt'},
        'link': {'path': 'https://x', 'title': 'View'}
    }
    result = process_event_data(event)
    assert isinstance(result['title'], (LiteralString, str))
    assert isinstance(result['expiration'], QuotedString)
    assert isinstance(result['image']['path'], (QuotedString, NoQuoteString))
    assert isinstance(result['link']['title'], (QuotedString, NoQuoteString))

def test_events_are_sorted_by_date_after_adding_upcoming():
    existing = [
        {'title': 'Event A', 'date': 'APR 1, 2026', 'expiration': '20260401', 'uid': 'event-a', 'description': ''},
    ]
    upcoming = [
        WCCEvent(title='Event B', date='MAR 13, 2025', expiration='20250313', uid='event-b', description='')
    ]
    all_events = add_upcoming_events_to_existing_events(upcoming, existing)
    assert len(all_events) == 2
    assert all_events[0]['uid'] == 'event-b'  # Event B is earlier than Event A