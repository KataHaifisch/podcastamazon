import urllib.request
import xml.etree.ElementTree as ET
import re
from xml.sax.saxutils import escape

SC_FEED_URL = "https://feeds.soundcloud.com/users/soundcloud:users:173046334/sounds.rss"
ARCHIV_URL = "https://raw.githubusercontent.com/KataHaifisch/podcastamazon/main/katahaifisch_archiv.xml"
PODCAST_20MIN_FILE = "katahaifisch_podcasts.xml"  # Korrigiert: ohne 's'
ALL_TRACKS_FILE = "applekatahaifisch_all.xml"

def parse_duration(dur_str):
    if not dur_str:
        return 0
    if ":" in dur_str:
        parts = [int(p) for p in dur_str.split(":")]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    try:
        return int(dur_str)
    except:
        return 0

def extract_track_id(text):
    m = re.search(r"(\d{6,})", text)
    return m.group(1) if m else text.strip()

def format_op3_url(raw_url):
    """Verhindert doppelte OP3-Präfixe und sichert saubere https-Streams."""
    clean = raw_url.replace("https://op3.dev/e/", "").replace("http://", "https://")
    return f"https://op3.dev/e/{clean}"

def clean_xml_content(xml_text):
    # Verhindert Mehrfach-Ersetzungen von OP3
    xml_text = re.sub(
        r'(url=")(?:https://op3\.dev/e/)*(https?://feeds\.soundcloud\.com/stream/[^"]+")',
        r'\1https://op3.dev/e/\2',
        xml_text
    )
    xml_text = re.sub(
        r"<guid([^>]*)>.*?(?:tracks[:/]|)(\d{6,})</guid>",
        r"<guid\1>tag:soundcloud,2010:tracks/\2</guid>",
        xml_text
    )
    return xml_text.replace("t500x500", "t3000x3000")

def replace_tag_if_changed(item_xml, tag, new_inner_text):
    """Ersetzt den Inhalt eines Tags im bestehenden <item>, falls er sich geändert hat."""
    pattern = rf"<{re.escape(tag)}(?:\s[^>]*)?>.*?</{re.escape(tag)}>"
    old_match = re.search(pattern, item_xml, flags=re.DOTALL)
    if not old_match:
        return item_xml, False

    new_block = f"<{tag}><![CDATA[{new_inner_text}]]></{tag}>"
    if old_match.group(0) == new_block:
        return item_xml, False

    updated_xml = re.sub(pattern, lambda _: new_block, item_xml, count=1, flags=re.DOTALL)
    return updated_xml, True

def replace_image_if_changed(item_xml, new_img_url):
    """Ersetzt oder ergänzt <itunes:image href="..."/> im bestehenden <item>, falls sich die URL geändert hat."""
    if not new_img_url:
        return item_xml, False

    pattern = r"<itunes:image\b[^>]*(?:/>|>\s*</itunes:image>)"
    old_match = re.search(pattern, item_xml, flags=re.DOTALL)
    new_block = f'<itunes:image href="{new_img_url}"/>'

    if old_match:
        href_match = re.search(r'href\s*=\s*(["\'])(.*?)\1', old_match.group(0))
        old_url = href_match.group(2) if href_match else ""
        if old_url == new_img_url:
            return item_xml, False
        updated_xml = re.sub(pattern, lambda _: new_block, item_xml, count=1, flags=re.DOTALL)
        return updated_xml, True

    # Falls im bestehenden <item> noch kein <itunes:image> vorhanden war, sauber vor </item> einfügen
    updated_xml = re.sub(
        r"([ \t]*)</item>",
        lambda m: f"{m.group(1)}  {new_block}\n{m.group(1)}</item>",
        item_xml,
        count=1,
    )
    return updated_xml, (updated_xml != item_xml)

# 1. Aktuellen SoundCloud-Feed laden
req = urllib.request.Request(SC_FEED_URL, headers={"User-Agent": "Mozilla/5.0"})
with urllib.request.urlopen(req) as resp:
    sc_xml = resp.read()
root_sc = ET.fromstring(sc_xml)
channel_sc = root_sc.find("channel")
ns = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}

# 2. Archiv laden
try:
    req_arch = urllib.request.Request(ARCHIV_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req_arch) as resp:
        arch_xml = resp.read().decode("utf-8")
    archive_items = re.findall(r"(<item>.*?</item>)", arch_xml, re.DOTALL)
except:
    archive_items = []

def process_feed(file_path, filter_20min=False):
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
    except FileNotFoundError:
        print(f"Datei {file_path} nicht gefunden, wird übersprungen.")
        return

    content = clean_xml_content(content)

    existing_guids = re.findall(r"<guid[^>]*>(.*?)</guid>", content, re.DOTALL)
    existing_ids = {extract_track_id(g) for g in existing_guids if g.strip()}

    sc_updates = {}
    new_items = []
    for item in channel_sc.findall("item"):
        guid_el = item.find("guid")
        guid_raw = guid_el.text.strip() if guid_el is not None and guid_el.text else ""
        track_id = extract_track_id(guid_raw)

        if not track_id:
            continue

        title_el = item.find("title")
        title = title_el.text if title_el is not None and title_el.text else ""
        desc_el = item.find("description")
        desc = desc_el.text if desc_el is not None and desc_el.text else title
        # Verhindere defekte CDATA-Blöcke
        clean_desc = desc.replace("]]>", "]]&gt;")

        summary_el = item.find("itunes:summary", ns)
        clean_summary = (
            summary_el.text.replace("]]>", "]]&gt;")
            if summary_el is not None and summary_el.text
            else None
        )

        img = item.find("itunes:image", ns)
        img_url = img.attrib.get("href", "").strip() if img is not None else ""
        img_url = img_url.replace("t500x500", "t3000x3000")
        img_url = escape(img_url, {'"': "&quot;"}) if img_url else ""

        # Für bestehende Episoden aktuelle Beschreibung und aktuelles Cover merken
        if track_id in existing_ids:
            sc_updates[track_id] = (clean_desc, clean_summary, img_url)
            continue

        dur_el = item.find("itunes:duration", ns)
        dur_sec = parse_duration(dur_el.text.strip()) if dur_el is not None and dur_el.text else 0

        if filter_20min and dur_sec < 1200:
            continue

        pub_date_el = item.find("pubDate")
        pub_date = pub_date_el.text if pub_date_el is not None and pub_date_el.text else ""

        enc = item.find("enclosure")
        raw_enc_url = enc.attrib.get("url", "") if enc is not None else ""
        enc_url = format_op3_url(raw_enc_url)

        canonical_guid = f"tag:soundcloud,2010:tracks/{track_id}"

        item_xml = f"""    <item>
      <title><![CDATA[{title}]]></title>
      <description><![CDATA[{clean_desc}]]></description>
      <pubDate>{pub_date}</pubDate>
      <guid isPermaLink="false">{canonical_guid}</guid>
      <enclosure url="{enc_url}" length="0" type="audio/mpeg"/>
      <itunes:duration>{dur_sec}</itunes:duration>
      <itunes:image href="{img_url}"/>
    </item>"""
        new_items.append(item_xml)
        existing_ids.add(track_id)

    # Beschreibungen und Cover bestehender Episoden aktualisieren (guid/enclosure/pubDate bleiben unberührt)
    updated_desc_count = 0
    updated_img_count = 0
    if sc_updates:
        def update_existing_item(match):
            nonlocal updated_desc_count, updated_img_count
            item_xml = match.group(0)
            g = re.search(r"<guid[^>]*>(.*?)</guid>", item_xml, re.DOTALL)
            if not g:
                return item_xml

            t_id = extract_track_id(g.group(1))
            if t_id not in sc_updates:
                return item_xml

            new_desc, new_summary, new_img_url = sc_updates[t_id]
            desc_changed = False

            item_xml, d_ch = replace_tag_if_changed(item_xml, "description", new_desc)
            if d_ch:
                desc_changed = True

            if new_summary is not None:
                item_xml, s_ch = replace_tag_if_changed(item_xml, "itunes:summary", new_summary)
                if s_ch:
                    desc_changed = True

            if desc_changed:
                updated_desc_count += 1

            item_xml, img_changed = replace_image_if_changed(item_xml, new_img_url)
            if img_changed:
                updated_img_count += 1

            return item_xml

        content = re.sub(
            r"<item(?:\s[^>]*)?>.*?</item>",
            update_existing_item,
            content,
            flags=re.DOTALL,
        )

    extra_archive = []
    if not filter_20min:
        for it in archive_items:
            g = re.search(r"<guid[^>]*>(.*?)</guid>", it)
            if g:
                arch_track_id = extract_track_id(g.group(1))
                if arch_track_id not in existing_ids:
                    extra_archive.append(clean_xml_content(it))
                    existing_ids.add(arch_track_id)

    if new_items:
        first_item_match = re.search(r"(\s*<item>)", content)
        if first_item_match:
            pos = first_item_match.start()
            content = content[:pos] + "\n" + "\n".join(new_items) + content[pos:]
        else:
            channel_end = content.rfind("</channel>")
            if channel_end != -1:
                content = content[:channel_end] + "\n".join(new_items) + "\n  " + content[channel_end:]

    if extra_archive:
        channel_end = content.rfind("</channel>")
        if channel_end != -1:
            content = content[:channel_end] + "\n".join(extra_archive) + "\n  " + content[channel_end:]

    with open(file_path, "w", encoding="utf-8") as f:
        f.write(content)

    print(
        f"{file_path}: {len(new_items)} neu, "
        f"{updated_desc_count} Beschreibung(en) aktualisiert, "
        f"{updated_img_count} Cover aktualisiert, "
        f"{len(extra_archive)} aus Archiv ergänzt."
    )

process_feed(ALL_TRACKS_FILE, filter_20min=False)
process_feed(PODCAST_20MIN_FILE, filter_20min=True)
print("Feeds für Apple und Amazon erfolgreich aktualisiert!")
