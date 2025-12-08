import os
import time
import re
import requests
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

# --- Configuration ---
BASE_URL = "https://www.visionias.in/resources/toppers-answer-copy/"
OUTPUT_DIR = "Vision_IAS_Toppers"
DOWNLOAD_TIMEOUT = 30

def setup_driver():
    """Sets up the headless Chrome driver."""
    chrome_options = Options()
    # chrome_options.add_argument("--headless") # Comment this out to SEE the browser working
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    service = Service(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=chrome_options)

def sanitize(name):
    """Cleans up names for folder creation."""
    return re.sub(r'[<>:"/\\|?*]', '', name).strip()

def download_file(url, folder, filename):
    """Follows the redirect and downloads the PDF."""
    try:
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, filename)
        
        if os.path.exists(path):
            print(f"    [Skipped] Exists: {filename}")
            return

        # Request with stream to handle redirects automatically
        with requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT) as r:
            r.raise_for_status()
            # Try to get filename from header if generic name passed
            if "Content-Disposition" in r.headers:
                cd = r.headers["Content-Disposition"]
                fname = re.findall("filename=(.+)", cd)
                if fname:
                    filename = sanitize(fname[0].strip('"'))
                    path = os.path.join(folder, filename)

            with open(path, 'wb') as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
        print(f"    [Downloaded] {filename}")
    except Exception as e:
        print(f"    [Error] {e}")

def get_all_cards(driver):
    """Scrolls to bottom to load all cards."""
    last_height = driver.execute_script("return document.body.scrollHeight")
    while True:
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(2) # Wait for cards to load
        new_height = driver.execute_script("return document.body.scrollHeight")
        if new_height == last_height:
            break
        last_height = new_height
    
    soup = BeautifulSoup(driver.page_source, "html.parser")
    # Identify cards by the 'View / Download' button usually found in them
    # This selector finds the container of the button
    return soup.find_all("div", class_="col-md-4") # Adjust class based on inspection if needed

def main():
    driver = setup_driver()
    try:
        driver.get(BASE_URL)
        print("Waiting for page to load...")
        WebDriverWait(driver, 15).until(EC.presence_of_element_located((By.TAG_NAME, "body")))

        # 1. Identify Sidebar Categories (Subjects)
        # Note: We find links in the sidebar container. Update selector if sidebar class differs.
        # Assuming sidebar is on the left, we look for the specific list text.
        sidebar_xpath = "//div[contains(@class, 'sidebar')]//a | //ul[contains(@class, 'list-group')]//a"
        categories = driver.find_elements(By.XPATH, sidebar_xpath)
        
        # We extract names and hrefs/IDs to loop through
        category_data = []
        for cat in categories:
            name = cat.text.strip()
            if name and name not in ["Latest Copy", "Essay", "General Studies"]: # Add specific ones you want or keep all
                pass 
            if name: # Store all found categories
                category_data.append(name)
        
        # Clean list - removing duplicates or irrelevant links
        category_data = sorted(list(set(category_data)))
        print(f"Found Categories: {category_data}")

        # If auto-detection fails, manually specify key subjects to be safe
        # category_data = ["Essay", "General Studies", "Ethics", "Economics", "Geography"] 

        for subject in category_data:
            print(f"\n--- Processing Category: {subject} ---")
            
            # Click the category to load it
            try:
                link = driver.find_element(By.PARTIAL_LINK_TEXT, subject)
                link.click()
                time.sleep(3) # Wait for reload
            except:
                print(f"Could not click category {subject}, skipping...")
                continue

            # Scroll to load all
            cards = get_all_cards(driver)
            print(f"Found {len(cards)} cards for {subject}.")

            for card in cards:
                try:
                    text_content = card.get_text()
                    
                    # --- FILTER: ENGLISH ONLY ---
                    if "English" not in text_content:
                        continue

                    # Extract Name (Usually the first bold text or h4/h5)
                    name_tag = card.find(["h4", "h5", "h6"])
                    topper_name = sanitize(name_tag.get_text(strip=True)) if name_tag else "Unknown_Topper"

                    # Extract Year (optional)
                    year = "2024" # Default or regex find 
                    if "2023" in text_content: year = "2023"
                    elif "2022" in text_content: year = "2022"

                    # Find Download Link
                    link_tag = card.find("a", href=True)
                    if not link_tag: continue
                    
                    file_url = link_tag['href']
                    if not file_url.startswith("http"):
                        file_url = "https://www.visionias.in" + file_url

                    # Create Folder Structure: Vision_IAS / Subject / Topper_Name
                    save_folder = os.path.join(OUTPUT_DIR, sanitize(subject), topper_name)
                    file_name = f"{topper_name}_{year}.pdf"

                    download_file(file_url, save_folder, file_name)

                except Exception as card_error:
                    continue

    finally:
        driver.quit()
        print("\nAll downloads completed.")

if __name__ == "__main__":
    main()