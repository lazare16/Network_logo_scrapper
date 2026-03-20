import csv
from ddgs import DDGS
import time
import random
import requests
from bs4 import BeautifulSoup
from PIL import Image
from io import BytesIO
import os

# Create output folder if it doesn't exist
os.makedirs("Networks_logos", exist_ok=True)

# Statistics
stats = {
    "urls_found": 0,
    "urls_not_found": 0,
    "images_saved": 0,
    "images_failed": 0,
}

def domain_discovery(name):
    with DDGS() as ddgs:
        results = list(ddgs.text(f"{name} network provider official website", max_results=1))
    
    if results:
        return results[0]['href']
    
    with open("URL_not_found.txt", "a") as f:
        f.write(f"name: {name}, URL: Not found\n")
    return None

def scrape_logo(url):
    try:
        res = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=5)
        soup = BeautifulSoup(res.text, 'html.parser')
        
        logo = soup.find('img', attrs={
            'class': lambda c: c and 'logo' in c.lower()
        }) or soup.find('img', attrs={
            'alt': lambda a: a and 'logo' in a.lower()
        })
        
        return logo['src'] if logo else None
    except:
        return None

def get_favicon(url):
    domain = url.split('/')[2]
    return f"https://www.google.com/s2/favicons?domain={domain}&sz=128"

def download_and_save(image_url, name, base_url):
    try:
        # Fix relative URLs e.g. "/images/logo.png" → "https://example.com/images/logo.png"
        if image_url.startswith('/'):
            domain = '/'.join(base_url.split('/')[:3])
            image_url = domain + image_url

        res = requests.get(image_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=5)

        # Check the response is actually an image before passing to PIL
        content_type = res.headers.get('Content-Type', '')
        if 'image' not in content_type:
            raise ValueError(f"URL did not return an image (Content-Type: {content_type})")

        img = Image.open(BytesIO(res.content)).convert("RGBA")
        
        safe_name = name.replace("/", "_").replace("\\", "_")
        save_path = os.path.join("Networks_logos", f"{safe_name}.png")
        img.save(save_path, format="PNG")
        print(f"  ✔ Saved: {save_path}")
        stats["images_saved"] += 1

    except Exception as e:
        print(f"  ✘ Failed to save image for {name}: {e}")
        stats["images_failed"] += 1

with open('Network_list.csv', mode='r') as file:
    csvFile = csv.reader(file)
    for line in csvFile:
        name = line[0]
        print(f"\nProcessing: {name}")

        url = domain_discovery(name)
        if not url:
            print(f"  ✘ No URL found")
            stats["urls_not_found"] += 1
            continue

        stats["urls_found"] += 1
        print(f"  ✔ URL: {url}")

        logo_url = scrape_logo(url)

        if not logo_url:
            print("  ~ No logo found, falling back to favicon...")
            logo_url = get_favicon(url)

        download_and_save(logo_url, name, url)
        time.sleep(random.uniform(1, 3))

# Print final statistics
print("\n" + "="*40)
print("FINAL STATISTICS")
print("="*40)
print(f"  URLs found:       {stats['urls_found']}")
print(f"  URLs not found:   {stats['urls_not_found']}")
print(f"  Images saved:     {stats['images_saved']}")
print(f"  Images failed:    {stats['images_failed']}")
print(f"  Total processed:  {stats['urls_found'] + stats['urls_not_found']}")
print("="*40)