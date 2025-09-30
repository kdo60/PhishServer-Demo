import os
import sqlite3
import torch
import threading
import gc
import signal
import sys
import json
import re
import imagehash
import shutil
from tqdm import tqdm
from qwen_vl_utils import process_vision_info
from concurrent.futures import ThreadPoolExecutor
from PIL import Image
from transformers import AutoModelForImageClassification, AutoImageProcessor, Qwen2_5_VLForConditionalGeneration, AutoProcessor

#####################
### CONFIGURATION ###
#####################

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
print(f"Using device: {device}")

if torch.cuda.is_available():
    print(f"GPU available: {torch.cuda.get_device_name(0)}")
    print(f"GPU Memory: {torch.cuda.get_device_properties(0).total_memory / (1024 ** 3):.2f} GB")
    # Use half precision on GPU for memory efficiency
    torch.backends.cudnn.benchmark = True
else:
    print("Running on CPU - inference will be slower")
    # Set CPU optimizations
    torch.set_num_threads(min(4, torch.get_num_threads()))

# Thread lock for database operations
db_lock = threading.Lock()

# Global flag for graceful shutdown
shutdown_flag = threading.Event()

def signal_handler(signum, frame):
    print("\n[!] Keyboard interrupt received. Shutting down ...")
    shutdown_flag.set()
    sys.exit(0)

# Set up signal handler
signal.signal(signal.SIGINT, signal_handler)

def get_terminal_width():
    """Get the current terminal width, with fallback to 80"""
    try:
        return shutil.get_terminal_size().columns
    except:
        return 80

def create_progress_bar(total, desc, unit="items"):
    """Create a tqdm progress bar with dynamic width"""
    terminal_width = get_terminal_width()
    
    return tqdm(
        total=total, 
        desc=desc, 
        unit=unit,
        ncols=terminal_width,
        bar_format='{l_bar}{bar}| {n_fmt}/{total_fmt} [{elapsed}<{remaining}, {rate_fmt}{postfix}]'
    )

def clear_gpu_memory():
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
        torch.cuda.synchronize()
    gc.collect()
    print("🧹 GPU memory cleared")


############################
### CLASSIFICATION MODEL ###
############################

def load_SigLIP_model():
    model_path = "kdo60/siglip-phishcat-v1.00"
    try:
        print("📥 Loading SigLIP...")
        model = AutoModelForImageClassification.from_pretrained(model_path).to(device)
        processor = AutoImageProcessor.from_pretrained(model_path)
        model.eval()
        id2label = model.config.id2label
        print(f"✅ SigLIP loaded successfully on {device}")
        
        if torch.cuda.is_available():
            print(f"GPU memory allocated: {torch.cuda.memory_allocated() / 1e9:.2f} GB")
        
        return model, processor, id2label
    except Exception as e:
        print(f"❌ Failed to load SigLIP: {e}")
        raise


def unload_SigLIP_model(model, processor):
    print("🗑️ Unloading SigLIP...")
    del model, processor
    clear_gpu_memory()


def run_parallel_categorization(image_dir, db_path):
    model, processor, id2label = load_SigLIP_model()
    image_paths = sorted([
        os.path.join(image_dir, f)
        for f in os.listdir(image_dir)
        if f.endswith(".png") or f.endswith(".jpg") or f.endswith(".jpeg")
    ])
    if not image_paths:
        return
    
    if torch.cuda.is_available():
        max_workers = min(8, len(image_paths)) # GPU: Use fewer threads since GPU is fast
    else:
        max_workers = min(8, len(image_paths), torch.get_num_threads()) # CPU: Use more threads since CPU is slower

    print(f"🏷️ Using {max_workers} threads for {len(image_paths)} images...")
    pbar = create_progress_bar(len(image_paths), "Categorizing URLs", "URLs")

    # Use ThreadPoolExecutor for shared model access
    try:
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [
                executor.submit(categorize_single_image, image_path, db_path, model, processor, id2label)
                for image_path in image_paths
            ]
            
            for future in futures:
                if shutdown_flag.is_set():
                    print("[!] Shutdown requested, cancelling remaining tasks...")
                    executor.shutdown(wait=False)
                    break
                try:
                    future.result(timeout=30)  # 30 second timeout per image
                except Exception as e:
                    print(f"Thread error: {e}")
                pbar.update(1)    
    except KeyboardInterrupt:
        print("\n[!] Keyboard interrupt received during execution")
        shutdown_flag.set()
        return
    except Exception as e:
        print(f"[x] Error in categorization: {e}")
        raise
    finally:
        unload_SigLIP_model(model, processor)
    
    pbar.close()

def categorize_single_image(image_path, db_path, model, processor, id2label):
    """Categorize a single image using the global model"""
    # Check if shutdown was requested
    if shutdown_flag.is_set():
        return
    
    best_label = "Unknown"
    try:
        # Load and process image
        image = Image.open(image_path).convert("RGB")
        img_hash = str(imagehash.phash(image, hash_size=8))
        inputs = processor(images=image, return_tensors="pt")
        inputs = {k: v.to(device) for k, v in inputs.items()}
        
        # Check again before inference
        if shutdown_flag.is_set():
            return
        
        with torch.no_grad():
            outputs = model(**inputs)
            pred_id = outputs.logits.argmax(dim=-1).item()
            best_label = id2label[pred_id]

        # Update database with thread safety
        if not shutdown_flag.is_set():
            with db_lock:
                conn = sqlite3.connect(db_path, timeout=30.0) if db_path else None
                if conn:
                    try:
                        c = conn.cursor()
                        c.execute(
                            "UPDATE urls SET screenshot_label = ?, pHash = ? WHERE screenshot_path == ?",
                            (best_label, img_hash, image_path)
                        )
                        conn.commit()
                    finally:
                        conn.close()
        
        # Clean up memory
        del image, inputs, outputs
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        gc.collect()
                
    except Exception as e:
        if not shutdown_flag.is_set():
            print(f"[x] Error processing {image_path}: {e}")
    
    return best_label  # Return the label for single checks

# Keep the old function for backward compatibility
def categorize_screenshots(db_path, image_paths):
    """Legacy function - now uses threading internally"""
    for image_path in image_paths:
        categorize_single_image(image_path, db_path)


#############################
### BENIGN ANALYSIS MODEL ###
#############################

def load_Qwen_model():
    """Load vision-language model on GPU (after clearing previous model)"""
    try:
        print("📥 Loading Qwen...")
        model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
            "Qwen/Qwen2.5-VL-3B-Instruct", 
            torch_dtype="auto", 
            device_map="auto" 
        )
        if torch.cuda.is_available():
            print(f"GPU memory allocated: {torch.cuda.memory_allocated() / 1e9:.2f} GB")
        processor = AutoProcessor.from_pretrained("Qwen/Qwen2.5-VL-3B-Instruct")
        print(f"✅ Qwen loaded successfully")
        print_environment_info(model)
        return model, processor
    except Exception as e:
        print(f"❌ Failed to load Qwen: {e}")
        raise


def unload_Qwen_model(model, processor):
    """Safely unload Qwen model and clear memory"""
    print("🗑️ Unloading Qwen...")
    del model, processor
    clear_gpu_memory()


def run_batched_benign_analysis(db_path, batch, batch_size=3):
    batch_id = int(batch)
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    if batch_id > 0:
        c.execute("SELECT DISTINCT screenshot_path, pHash FROM urls WHERE screenshot_label == 'Benign' AND benign_analysis IS NULL AND email_id IN (SELECT id FROM emails_content WHERE batch_id == ?) GROUP BY pHash", (batch_id,))
    else:
        c.execute("SELECT DISTINCT screenshot_path, pHash FROM urls WHERE screenshot_label == 'Benign' AND (benign_analysis IS NULL OR benign_analysis LIKE 'JSON ERROR%') GROUP BY pHash")

    rows = c.fetchall()
    conn.close()
    if not rows:
        print("No benign images to analyze")
        return
    model, processor = load_Qwen_model()
    
    pbar = create_progress_bar(len(rows), "Analyzing Benign Images", "Image")
 
    for i in range(0, len(rows), batch_size):
        chunk = rows[i:i+batch_size]
        image_paths, pHashes = zip(*chunk)
        analyze_benign_images(db_path, image_paths, pHashes, model, processor)
        pbar.update(len(chunk))

    pbar.close()
    unload_Qwen_model(model, processor)


def analyze_benign_images(db_path, image_paths, pHashes, model, processor):
    json_output = ""
    output_texts = get_qwen_batch_inference(image_paths, model, processor)
    if not output_texts:
        return "Analysis Error"
    
    if not db_path: # No DB for single checks
        try:
            return json.loads(output_texts[0].strip()).get("page_type", "")
        except json.JSONDecodeError:
            return f"JSON Error: {str(output_texts[0].strip())}"

    conn = sqlite3.connect(db_path, timeout=30.0)
    c = conn.cursor()
    for pHash, result in zip(pHashes, output_texts):
        try:
            json_output = json.loads(result.strip())
            page_type = json_output.get("page_type", "").upper()
            c.execute(
                "UPDATE urls SET benign_analysis = ? WHERE pHash == ?",
                (page_type, pHash),
            )
            if page_type == "CREDENTIAL FORM/LOGIN PAGE":
                c.execute("UPDATE urls SET screenshot_label = 'Credential_Harvesting' WHERE pHash == ?", (pHash,))
            elif page_type == "ERROR PAGE":
                c.execute("UPDATE urls SET screenshot_label = 'Error_Page' WHERE pHash == ?", (pHash,))
        except json.JSONDecodeError:
            json_output = result.strip()  # fallback if not JSON
            page_type_match = re.search(r'"page_type":\s*"([^"]*)"', json_output)
            if page_type_match:
                page_type = page_type_match.group(1)
                json_output = page_type
            else:
                json_output = f"JSON Error: {str(json_output)}"

            c.execute(
                "UPDATE urls SET benign_analysis = ? WHERE pHash == ?",
                (f"{json_output}", pHash),
            )
    conn.commit()
    conn.close()

    return json_output


def get_qwen_batch_inference(image_paths, model, processor):
    messages_batch = []
    curr_image = ""
    try: 
        for image_path in image_paths:
            curr_image = image_path
            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "image": image_path, "resized_height": 512, "resized_width": 512},
                        {"type": "text", "text": get_benign_analysis_prompt()},
                    ],
                }
            ]
            messages_batch.append(messages)

        texts = [processor.apply_chat_template(msg, tokenize=False, add_generation_prompt=True) for msg in messages_batch]
        img_inputs, vid_inputs = process_vision_info(messages_batch)

        # Collate into batch tensors
        inputs = processor(
            text=texts,
            images=img_inputs,
            videos=vid_inputs,
            padding=True,
            return_tensors="pt",
        ).to(model.device)

        # Inference
        generated_ids = model.generate(**inputs, max_new_tokens=128)
        generated_ids_trimmed = [
            out_ids[len(in_ids) :] for in_ids, out_ids in zip(inputs.input_ids, generated_ids)
        ]
        output_texts = processor.batch_decode(
            generated_ids_trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False
        )

        # String cleanup
        for i in range(len(output_texts)):
            if output_texts[i].startswith("```json") and output_texts[i].endswith("```"):
                output_texts[i] = output_texts[i][7:-3].strip()
            elif output_texts[i].startswith("```") and output_texts[i].endswith("```"):
                output_texts[i] = output_texts[i][3:-3].strip()
            elif output_texts[i].startswith("`") and output_texts[i].endswith("`"):
                output_texts[i] = output_texts[i][1:-1].strip()
        
        return output_texts
    
    except Exception as e:
        print(f"Error analyzing benign image {curr_image}: {e}")

        return None


#############################
####### MISCELLANEOUS #######
#############################

def find_similar_images_in_database(db_path):    
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    
    # Get total count for progress bar
    c.execute("SELECT COUNT(DISTINCT screenshot_path) FROM urls WHERE screenshot_path IS NOT NULL AND pHash IS NULL")
    total_to_process = c.fetchone()[0]
    
    pbar = create_progress_bar(total_to_process, "Processing Images", "Images")
        
    # Load existing hashes from database
    c.execute('SELECT screenshot_path, pHash FROM urls WHERE screenshot_path IS NOT NULL AND pHash IS NOT NULL ORDER BY group_id, pHash asc')
    rows = c.fetchall()
    image_data = []
    
    for path, pHash_str in rows:
        try:
            # Convert string back to ImageHash object
            pHash = imagehash.hex_to_hash(pHash_str)
            image_data.append({
                'path': path,
                'hash': pHash
            })
        except Exception as e:
            print(f"Error converting hash for {path}: {e}")
    c.execute("SELECT DISTINCT screenshot_path FROM urls WHERE screenshot_path IS NOT NULL AND pHash IS NULL")
    screenshot_paths = [row[0] for row in c.fetchall()]
    conn.close()
    
    # Process remaining images
    for i, path in enumerate(screenshot_paths):
        if os.path.exists(path):
            img_hash = calculate_image_hash(path)
            if img_hash:
                img_data = {
                    'path': path,
                    'hash': img_hash
                }
                
                insert_pos = binary_search_insert(image_data, img_data, lambda x: x['hash'])
                image_data.insert(insert_pos, img_data)

        pbar.update(1)
    pbar.close()
    
    group_similar_images_binary_search(db_path, image_data, threshold=10)


def group_similar_images_binary_search(db_path, sorted_image_data, threshold=10):
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    pbar = create_progress_bar(len(sorted_image_data), "Grouping Images", "Images")
    last_group_in_db = c.execute("SELECT MAX(group_id) FROM urls").fetchone()[0]
    group_id = last_group_in_db + 1 if last_group_in_db is not None else 1
    
    current_group = [sorted_image_data[0]]
    
    for i in range(1, len(sorted_image_data)):
        current_img = sorted_image_data[i]
        
        # Check if current image is similar to any in current group
        is_similar = False
        for group_img in current_group:
            hash_diff = abs(current_img['hash'] - group_img['hash'])
            if hash_diff <= threshold:
                is_similar = True
                break
        
        if is_similar:
            current_group.append(current_img)
        else: # Start new group
            current_group = [current_img]
            group_id += 1

        c.execute("UPDATE urls SET group_id = ? WHERE screenshot_path = ?", (group_id, current_img['path']))
        pbar.update(1)

    conn.commit()
    conn.close()
    pbar.close()
    

def calculate_image_hash(image_path):
    """Calculate perceptual hash for an image"""
    try:
        image = Image.open(image_path).convert('RGB')
        return imagehash.phash(image, hash_size=8)
    except Exception as e:
        print(f"Error processing {image_path}: {e}")
        return None
    
    
def binary_search_insert(arr, item, key_func):
    """
    Manual binary search insertion using ImageHash subtraction for comparison
    Returns the index where item should be inserted to keep arr sorted
    """
    left, right = 0, len(arr)
    
    while left < right:
        mid = (left + right) // 2
        
        # Use ImageHash subtraction to compare - if result is 0, they're equal
        # If positive, item is "greater", if negative, item is "smaller"
        comparison = key_func(item) - key_func(arr[mid])
        
        if comparison == 0:
            # Equal hashes, insert after this position
            left = mid + 1
        elif comparison > 0:
            # item hash is "greater" than mid hash
            left = mid + 1
        else:
            # item hash is "smaller" than mid hash
            right = mid
    
    return left


def calculate_image_hash(image_path):
    """Calculate perceptual hash for an image"""
    try:
        image = Image.open(image_path).convert('RGB')
        return imagehash.phash(image, hash_size=8)
    except Exception as e:
        print(f"Error processing {image_path}: {e}")
        return None


def get_benign_analysis_prompt():
    return """
    Analyze the screenshot in detail from a user's perspective.  
    Describe the content in a way that will help classify it into categories for web page analysis.  
    Focus on what a user sees first and the main message they would notice.  

    1. page_type: Choose the best match from this set only:
    ["Credential Form/Login Page", "Invoice/Payment", "Survey/Questionnaire", "QR Code", "Calendar Form", "CAPTCHA Verification", "Error Page", "Informational Article/Content", "Marketing/Promotion", "Subscription/Unsubscription", "Search Engine", "Social Media/Streaming Page", "Settings/Configuration Page", "Download Page", "Other"]

    2. main_text: Provide the exact main visible text or headline that stands out.

    Respond in the following JSON format only:
    {
        "page_type": "",
        "main_text": ""
    }
    """


def print_environment_info(model):
    print(f"Model device: {next(model.parameters()).device}")
    print(f"Model dtype: {next(model.parameters()).dtype}")
    print(f"Model memory usage: {sum(p.numel() for p in model.parameters()) / 1e9:.2f}B parameters")

    if torch.cuda.is_available():
        print(f"CUDA device count: {torch.cuda.device_count()}")
        print(f"Current CUDA device: {torch.cuda.current_device()}")
        print(f"CUDA device name: {torch.cuda.get_device_name()}")
        print(f"CUDA memory allocated: {torch.cuda.memory_allocated() / 1e9:.2f} GB")
        print(f"CUDA memory reserved: {torch.cuda.memory_reserved() / 1e9:.2f} GB")
    else:
        print("Running on CPU - no CUDA info available")
    print("========================\n")