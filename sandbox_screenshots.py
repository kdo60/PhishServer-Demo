from pathlib import Path
from playwright.sync_api import sync_playwright
from multiprocessing import Pool, cpu_count
import sqlite3
from urllib.parse import urlparse
import os
import gc
from tqdm import tqdm
from dotenv import load_dotenv

load_dotenv()
MICROSOFT_LOGIN_URL = "login.microsoftonline.com"
TENANT_ID = os.getenv("TENANT_ID")


def run_parallel_screenshots(db_path, all_urls, output_dir, chunk_size=10):
    os.makedirs(output_dir, exist_ok=True)

    num_urls = len(all_urls)
    max_workers = min(15, cpu_count())  # Cap at 15 workers max
    num_workers = min(max_workers, num_urls // chunk_size + 1)

    print(f"📸 Taking screenshots for {num_urls} URLs using {num_workers} workers...")

    chunks = [all_urls[i:i+chunk_size] for i in range(0, num_urls, chunk_size)]

    args = [(chunk, f"chunk_{i}", output_dir, db_path) for i, chunk in enumerate(chunks)]
    with Pool(num_workers) as pool:
        pool.starmap(take_screenshots, args)
        pool.close()
        pool.join()


def take_screenshots(urls, file_prefix, output_dir, db_path):
    Path(output_dir).mkdir(exist_ok=True)
    conn = sqlite3.connect(db_path) if db_path else None
    c = conn.cursor() if conn else None
    screenshot_path = None
    tenant_website_check = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--ignore-certificate-errors"])
        for i, url in enumerate(urls, 1):
            file_name = f"{file_prefix}_{i}.png"
            screenshot_path = Path(output_dir) / file_name
            if screenshot_path.exists():
                count = 1
                while screenshot_path.exists():
                    screenshot_path = Path(output_dir) / f"{file_prefix}_{i}_{count}.png"
                    count += 1
            good_url = url
            is_pdf = url.lower().endswith(".pdf")
            if not is_pdf and not url.startswith("http://") and not url.startswith("https://"):
                good_url = "http://" + good_url

            context = browser.new_context(ignore_https_errors=True)
            page = context.new_page()
            ret = take_screenshot_update_db(page, good_url, screenshot_path, is_pdf, conn, c, url)
            if ret == 1:
                tenant_website_check = 1 # set to 1 for single-check to skip categorizing Microsoft login page
            clear_cookies(context, page)

            page.close()
            del page
            context.close()
            del context
            gc.collect()
            
        browser.close()
        del browser
        gc.collect()

    if conn:
        conn.close()

    if tenant_website_check == 1:
        return "Safe"
        
    return screenshot_path  # Return the last screenshot path for single checks


def take_screenshot_update_db(page, good_url, screenshot_path, is_pdf, conn, c, url):
    try:
        if good_url.startswith("mailto:") or good_url[7:13] == "mailto" or good_url[8:14] == "mailto":
            if c:
                c.execute("UPDATE urls SET screenshot_path = ?, screenshot_label = ? WHERE url == ?", (f"mailto link", "Unknown", url))
                conn.commit()
            print(f"ℹ️  Skipping mailto link: {good_url}")
            return 0
        
        page.goto(good_url, timeout=10000, wait_until="load")
        url_parse = urlparse(page.url)
        url_netloc = url_parse.netloc
        url_tenant = url_parse.path.split('/')[1] if len(url_parse.path.split('/')) > 1 else None

        # Check if the URL is our Microsoft login page
        if url_netloc == MICROSOFT_LOGIN_URL and url_tenant == TENANT_ID:
            if c:
                c.execute("UPDATE urls SET screenshot_label = ? WHERE url == ?", ("Safe", url))
                conn.commit()
            print(f"ℹ️  Skipping screenshot for tenant's Microsoft login page: {good_url}")
            return 1
        if not is_pdf:
            select_cookies(page)
        page.screenshot(path=str(screenshot_path))

        if c:
            c.execute("UPDATE urls SET screenshot_path = ? WHERE url == ?", (str(screenshot_path), url))
            conn.commit()
        print(f"✅ Screenshot saved for {good_url} at {screenshot_path}")
        return 0
    
    except Exception as e:
        pass
    
    try:
        page.wait_for_timeout(5000)
        page.screenshot(path=str(screenshot_path))
        if c:
            c.execute("UPDATE urls SET screenshot_path = ? WHERE url == ?", (str(screenshot_path), url))
            conn.commit()
        print(f"✅ Screenshot saved for {good_url} at {screenshot_path}")
        return 0
    
    except Exception as e:
        if c:
            c.execute("UPDATE urls SET screenshot_path = ?, screenshot_label = ? WHERE url == ?", (f"Error", "Error_Page", url))
            conn.commit()
        print(f"❌ Error taking screenshot for {good_url}: {e}")
        return -1
    

def select_cookies(page):
    try:
        # Add site-specific selectors (e.g., Cookiebot)
        cookie_selectors = ['#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll']  # Cookiebot "Allow All"
        for selector in cookie_selectors:
            locator = page.locator(selector).first
            if locator.is_visible():
                locator.click()
                page.wait_for_timeout(1000)
                break
    except Exception:
        pass


def clear_cookies(context, page):
    try:
        context.clear_cookies()
        page.evaluate("localStorage.clear(); sessionStorage.clear();")
    except Exception:
        pass