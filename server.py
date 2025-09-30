import os
import uuid
import threading
import time
import socket
import subprocess
import shutil
import sandbox_screenshots
import categorizer 
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
from pathlib import Path

app = Flask(__name__)
CORS(app)  # Enable CORS for browser extension

# Configuration
TEMP_SCREENSHOTS_DIR = "Resources/Screenshots/temp-analysis"
ANALYSIS_RESULTS = {}  # Store analysis results temporarily
CLEANUP_INTERVAL = 120  # Clean up results after 2 minutes
modelSL, processorSL, id2label = categorizer.load_SigLIP_model()
modelQW, processorQW = categorizer.load_Qwen_model()

class URLAnalyzer:
    def __init__(self):
        self.ensure_temp_dir()
    
    def ensure_temp_dir(self):
        Path(TEMP_SCREENSHOTS_DIR).mkdir(parents=True, exist_ok=True)
    
    def analyze_urls(self, urls, session_id):
        results = {
            'session_id': session_id,
            'status': 'processing',
            'urls': {},
            'total_count': len(urls),
            'processed_count': 0,
            'timestamp': time.time()
        }
        
        # Store initial results
        ANALYSIS_RESULTS[session_id] = results
        
        try:
            session_dir = os.path.join(TEMP_SCREENSHOTS_DIR, session_id)
            os.makedirs(session_dir, exist_ok=True)
            
            for i, url in enumerate(urls):
                try:
                    print(f"Analyzing URL {i+1}/{len(urls)}: {url}")
                    
                    # Take screenshot
                    screenshot_path = sandbox_screenshots.take_screenshots(
                        [url], 
                        f"session_{session_id}_{i}", 
                        session_dir, 
                        db_path=None,
                    )
                    screenshot_path = str(screenshot_path)
                
                    # Categorize screenshot
                    category = "Unknown"
                    if screenshot_path != "Safe":
                        category = categorizer.categorize_single_image(
                            screenshot_path,
                            db_path=None,
                            model=modelSL,
                            processor=processorSL,
                            id2label=id2label
                        )
                    else:
                        # URL was deemed safe, no screenshot taken
                        category = "Safe"

                    print(f"Initial category for URL {url}: {category}")
                    
                    if category == "Benign":
                        category = categorizer.analyze_benign_images(
                            db_path=None,
                            image_paths=[screenshot_path],
                            pHashes=None,
                            model=modelQW,
                            processor=processorQW
                        )

                    # Store results
                    results['urls'][url] = {
                        'category': category,
                        'screenshot_path': screenshot_path if screenshot_path != "Safe" else None,
                        'risk_level': self.get_risk_level(category),
                        'status': 'completed'
                    }
                        
                    results['processed_count'] = i + 1
                    
                except Exception as e:
                    print(f"Error analyzing URL {url}: {str(e)}")
                    results['urls'][url] = {
                        'category': 'Analysis Failed',
                        'screenshot_path': None,
                        'risk_level': 'unknown',
                        'status': 'failed',
                        'error': str(e)
                    }
                    results['processed_count'] = i + 1

            results['status'] = 'completed'
            print(f"Analysis completed for session {session_id}")
            
        except Exception as e:
            print(f"Analysis failed for session {session_id}: {str(e)}")
            results['status'] = 'failed'
            results['error'] = str(e)
        
        # Update stored results
        ANALYSIS_RESULTS[session_id] = results

        return results
    
    def get_risk_level(self, category):
        """Map category to risk level"""
        risk_mapping = {
            'Credential_Harvesting': 'high',
            'Malicious_Download': 'high',
            'Error_Page': 'medium',
            'Safe': 'safe',
            'Benign': 'unknown',
        }
        return risk_mapping.get(category, 'unknown')


# Initialize analyzer
analyzer = URLAnalyzer()

@app.route('/health', methods=['GET'])
def health_check():
    """Health check endpoint"""
    return jsonify({'status': 'healthy', 'service': 'url-analyzer'})

@app.route('/analyze', methods=['POST'])
def analyze_urls():
    """Analyze URLs from the extension"""
    try:
        data = request.get_json()
        urls = data.get('urls', [])
        
        if not urls:
            return jsonify({'error': 'No URLs provided'}), 400
        
        # Generate unique session ID
        session_id = str(uuid.uuid4())
        
        # Start analysis in background thread
        def run_analysis():
            analyzer.analyze_urls(urls, session_id)
        
        analysis_thread = threading.Thread(target=run_analysis)
        analysis_thread.daemon = True
        analysis_thread.start()
        
        return jsonify({
            'session_id': session_id,
            'status': 'started',
            'message': f'Analysis started for {len(urls)} URLs',
            'urls_count': len(urls)
        })
        
    except Exception as e:
        print(f"Error in analyze endpoint: {str(e)}")
        return jsonify({'error': str(e)}), 500

@app.route('/status/<session_id>', methods=['GET'])
def get_analysis_status(session_id):
    """Get analysis status and results"""
    try:
        if session_id not in ANALYSIS_RESULTS:
            return jsonify({'error': 'Session not found'}), 404
        
        results = ANALYSIS_RESULTS[session_id]
        
        # Create response without file paths for security
        response = {
            'session_id': session_id,
            'status': results['status'],
            'total_count': results['total_count'],
            'processed_count': results['processed_count'],
            'timestamp': results['timestamp']
        }
        
        if results['status'] == 'completed':
            response['results'] = {}
            for url, data in results['urls'].items():
                response['results'][url] = {
                    'category': data['category'],
                    'risk_level': data['risk_level'],
                    'status': data['status'],
                    'has_screenshot': data['screenshot_path'] is not None
                }
                if 'error' in data:
                    response['results'][url]['error'] = data['error']
        
        if 'error' in results:
            response['error'] = results['error']
        
        return jsonify(response)
        
    except Exception as e:
        print(f"Error in status endpoint: {str(e)}")
        return jsonify({'error': str(e)}), 500


@app.route('/wait/<session_id>', methods=['GET'])
def wait_for_completion(session_id):
    """Long polling endpoint - waits for analysis completion or timeout"""
    try:
        timeout = int(request.args.get('timeout', 30))  # Default 30 seconds
        max_timeout = 60  # Maximum 60 seconds
        timeout = min(timeout, max_timeout)
        
        start_time = time.time()
        
        if session_id not in ANALYSIS_RESULTS:
            return jsonify({'error': 'Session not found'}), 404
        
        # Poll until completion or timeout
        while time.time() - start_time < timeout:
            results = ANALYSIS_RESULTS[session_id]
            
            # Check if analysis is complete
            if results['status'] in ['completed', 'failed']:
                response = {
                    'session_id': session_id,
                    'status': results['status'],
                    'total_count': results['total_count'],
                    'processed_count': results['processed_count'],
                    'timestamp': results['timestamp'],
                    'completed': True
                }
                
                if results['status'] == 'completed':
                    response['results'] = {}
                    for url, data in results['urls'].items():
                        response['results'][url] = {
                            'category': data['category'],
                            'risk_level': data['risk_level'],
                            'status': data['status'],
                            'has_screenshot': data['screenshot_path'] is not None
                        }
                        if 'error' in data:
                            response['results'][url]['error'] = data['error']
                
                if 'error' in results:
                    response['error'] = results['error']
                
                return jsonify(response)
            
            # Send progress update if significant change
            current_progress = results['processed_count']
            if hasattr(wait_for_completion, 'last_progress') and \
               current_progress != wait_for_completion.last_progress:
                wait_for_completion.last_progress = current_progress
                return jsonify({
                    'session_id': session_id,
                    'status': results['status'],
                    'total_count': results['total_count'],
                    'processed_count': current_progress,
                    'timestamp': results['timestamp'],
                    'completed': False,
                    'progress_update': True
                })
            
            if not hasattr(wait_for_completion, 'last_progress'):
                wait_for_completion.last_progress = current_progress
            
            # Sleep for a short interval before checking again
            time.sleep(1)
        
        # Timeout reached, return current status
        results = ANALYSIS_RESULTS[session_id]
        return jsonify({
            'session_id': session_id,
            'status': results['status'],
            'total_count': results['total_count'],
            'processed_count': results['processed_count'],
            'timestamp': results['timestamp'],
            'completed': False,
            'timeout': True
        })
        
    except Exception as e:
        print(f"Error in long polling endpoint: {str(e)}")
        return jsonify({'error': str(e)}), 500

@app.route('/screenshot/<session_id>/<path:url>', methods=['GET'])
def get_screenshot(session_id, url):
    """Get screenshot for a specific URL"""
    try:
        # First try to get from active sessions
        if session_id in ANALYSIS_RESULTS:
            results = ANALYSIS_RESULTS[session_id]
            
            if url in results['urls'] and results['urls'][url]['screenshot_path']:
                screenshot_path = results['urls'][url]['screenshot_path']
                
                if os.path.exists(screenshot_path):
                    return send_file(screenshot_path, mimetype='image/png')
        
        # If not found in active sessions, try to find screenshot file directly
        # This allows viewing screenshots from previous sessions that are no longer in memory
        session_dir = os.path.join(TEMP_SCREENSHOTS_DIR, session_id)
        if os.path.exists(session_dir):
            for filename in os.listdir(session_dir):
                if filename.endswith('.png'):
                    file_path = os.path.join(session_dir, filename)
                    if os.path.exists(file_path):
                        # For now, return the first PNG file found
                        # You might want to implement better matching logic
                        return send_file(file_path, mimetype='image/png')
        
        return jsonify({'error': 'Screenshot not found'}), 404
        
    except Exception as e:
        print(f"Error in screenshot endpoint: {str(e)}")
        return jsonify({'error': str(e)}), 500

@app.route('/analyze-file', methods=['POST'])
def analyze_image():
    """Analyze uploaded image file"""
    try:
        if 'file' not in request.files:
            return jsonify({'error': 'No file provided'}), 400
        
        file = request.files['file']
        if file.filename == '':
            return jsonify({'error': 'No file selected'}), 400
        
        # Check file type
        allowed_extensions = {'html', 'htm', 'json', 'svg', 'txt', 'pdf', 'png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp'}
        file_ext = file.filename.rsplit('.', 1)[1].lower() if '.' in file.filename else ''
        
        if file_ext not in allowed_extensions:
            return jsonify({'error': 'Invalid file type. Please upload a valid file.'}), 400

        # Generate unique filename
        file_id = str(uuid.uuid4())
        filename = f"{file_id}.{file_ext}"
        
        # Create temp directory for manual uploads
        upload_dir = os.path.join(TEMP_SCREENSHOTS_DIR, "manual_uploads")
        os.makedirs(upload_dir, exist_ok=True)
        
        # Save uploaded file
        file_path = os.path.join(upload_dir, filename)
        file.save(file_path)
        
        # Categorize the image
        try:
            category = categorizer.categorize_single_image(file_path, db_path=None)
            
            # Initialize result structure
            result = {
                'category': category,
                'risk_level': analyzer.get_risk_level(category),
                'confidence': 0.85,  # Placeholder - you might want to get actual confidence from categorizer
                'file_id': file_id,
                'filename': file.filename,
                'preview_url': f"{request.host_url}preview/{file_id}",
                'status': 'completed'
            }
            
            # If the image is classified as benign, perform benign analysis
            if category == "Benign":
                benign_analysis = categorizer.analyze_single_benign_image(file_path)
                result['benign_analysis'] = benign_analysis
                result['category'] = "Benign"
            else:
                result['category'] = category
            
            # Store file info for preview serving
            ANALYSIS_RESULTS[f"upload_{file_id}"] = {
                'file_path': file_path,
                'result': result,
                'timestamp': time.time()
            }
            
            return jsonify(result)
            
        except Exception as e:
            # Clean up file on categorization error
            if os.path.exists(file_path):
                os.remove(file_path)
            raise e
            
    except Exception as e:
        print(f"Error in analyze-image endpoint: {str(e)}")
        return jsonify({'error': str(e)}), 500

@app.route('/preview/<file_id>', methods=['GET'])
def get_image_preview(file_id):
    """Get preview of uploaded image"""
    try:
        upload_key = f"upload_{file_id}"
        if upload_key not in ANALYSIS_RESULTS:
            return jsonify({'error': 'File not found'}), 404
        
        file_path = ANALYSIS_RESULTS[upload_key]['file_path']
        
        if not os.path.exists(file_path):
            return jsonify({'error': 'File not found on disk'}), 404
        
        return send_file(file_path)
        
    except Exception as e:
        print(f"Error in preview endpoint: {str(e)}")
        return jsonify({'error': str(e)}), 500
    
@app.route('/cleanup/<session_id>', methods=['DELETE'])
def cleanup_session(session_id):
    """Clean up session data and screenshots"""
    try:
        if session_id in ANALYSIS_RESULTS:
            # Remove session directory
            session_dir = os.path.join(TEMP_SCREENSHOTS_DIR, session_id)
            if os.path.exists(session_dir):
                shutil.rmtree(session_dir)
            
            # Remove from memory
            del ANALYSIS_RESULTS[session_id]
            
            return jsonify({'message': 'Session cleaned up successfully'})
        else:
            return jsonify({'error': 'Session not found'}), 404
            
    except Exception as e:
        print(f"Error in cleanup endpoint: {str(e)}")
        return jsonify({'error': str(e)}), 500

def cleanup_old_sessions():
    """Background task to clean up old sessions and orphaned directories"""
    while True:
        try:
            current_time = time.time()
            sessions_to_remove = []
            
            # Clean up analysis results older than CLEANUP_INTERVAL
            for session_id, data in ANALYSIS_RESULTS.items():
                if current_time - data['timestamp'] >= CLEANUP_INTERVAL:
                    sessions_to_remove.append(session_id)
            
            for session_id in sessions_to_remove:
                try:
                    session_dir = os.path.join(TEMP_SCREENSHOTS_DIR, session_id)
                    if os.path.exists(session_dir):
                        shutil.rmtree(session_dir)
                    del ANALYSIS_RESULTS[session_id]
                    print(f"Cleaned up old session: {session_id}")
                except Exception as e:
                    print(f"Error cleaning up session {session_id}: {str(e)}")
            
            time.sleep(60)  # Check every minute
            
        except Exception as e:
            print(f"Error in cleanup task: {str(e)}")
            time.sleep(60)


if __name__ == '__main__':
    hostname = subprocess.getoutput("hostname -I").split()[0]
    
    # Try to use port 45678 first, fallback to dynamic port if unavailable
    preferred_port = 45678
    port = preferred_port
    
    try:
        # Test if preferred port is available
        test_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        test_socket.bind(('', preferred_port))
        test_socket.close()
        print(f"Using preferred port: {preferred_port}")
    except OSError:
        # Port is busy, find a free port
        print(f"Port {preferred_port} is busy, finding alternative...")
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(('', 0))
        port = s.getsockname()[1]
        s.close()
        print(f"Using alternative port: {port}")

    # Start cleanup thread
    cleanup_thread = threading.Thread(target=cleanup_old_sessions)
    cleanup_thread.daemon = True
    cleanup_thread.start()
    
    print("Starting URL Analysis Server...")
    print(f"Server will be available at: http://{hostname}:{port}")
    print(f"Health check: http://{hostname}:{port}/health")
    
    try:
        app.run(host='0.0.0.0', port=port, threaded=True)
    except Exception as e:
        print(f"Failed to start server: {e}")
        if port == preferred_port:
            print("Retrying with dynamic port...")
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(('', 0))
            backup_port = s.getsockname()[1]
            s.close()
            print(f"Starting server on backup port: {backup_port}")
            app.run(host='0.0.0.0', port=backup_port, threaded=True)

    
