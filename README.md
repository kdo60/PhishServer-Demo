# Company Phishing Defense System - Chrome Extension

A Chrome extension that provides AI-powered phishing detection and email security analysis using company's advanced machine learning technology with enhanced benign analysis capabilities.

## Features

- 🔍 **URL Extraction**: Automatically finds all URLs in opened Outlook emails
- 🛡️ **Security Analysis**: Uses company's AI models to categorize URLs as safe or malicious
- 📸 **Screenshot Analysis**: Takes screenshots of URLs for visual inspection with detailed benign analysis
- ⚡ **Real-time Results**: Live analysis with progress tracking
- 🎯 **Risk Assessment**: Color-coded risk levels using company brand colors
- 🤖 **AI-Powered Benign Analysis**: Advanced analysis of benign content with page type, purpose, and main text extraction
- 🧹 **Auto Cleanup**: Temporary files are automatically cleaned up
- 🎨 **Company Branding**: Beautiful interface using company's brand colors and design language

## Risk Categories

- **High Risk**: 
  - Credential Harvesting (phishing sites trying to steal login credentials)
  - Malicious Download (sites hosting malware)
- **Medium Risk**: 
  - Error Page, Unknown (suspicious error pages, may be 50% credential harvesting)
- **Low Risk**: 
  - Verified / Safe Pages

## New Benign Analysis Features

When a screenshot is classified as benign, the extension now provides:
- **Page Type**: Identifies the type of webpage (Login Page, Information Article, etc.)
- **Purpose**: Determines the primary intent or expected user action
- **Main Text**: Extracts the key visible text or headline

This analysis helps users understand what they're looking at even when content is safe.

## Setup Instructions

### 0. Set up .env

Make sure you have a `Hugging Face` token and store it as `HUGGING_FACE_HUB_TOKEN` in `.env`.

### 1. Build Docker Container

```bash
make build
```

### 2. Start the Analysis Server

```bash
make run-server
```
Or if you have an `Nvidia` GPU
```bash
make run-server-gpu
```

The server will start on `http://localhost:5000`

### 4. Install Chrome Extension

1. Open Chrome and go to `chrome://extensions/`
2. Enable "Developer mode" (toggle in top right)
3. Click "Load unpacked"
4. Select the `URL_Check_ChromeExt` folder from this project
5. The extension should now appear in your extensions list

### 5. Using the Extension

1. **Open Outlook in your browser** (outlook.live.com or outlook.office.com)
2. **Open an email** that contains URLs
3. **Click the extension icon** in Chrome toolbar
4. **Click "Scrape URLs"** to extract URLs from the current email
5. **Click "Analyze URLs"** to start security analysis
6. **Wait for results** - you'll see real-time progress updates
7. **View results** with color-coded risk levels
8. **Click "View Screenshot"** to see what the URL looks like
9. **Click "Clear Results"** when done (or wait 5 minutes for auto-cleanup)

## Server API Endpoints

- `GET /health` - Server health check
- `POST /analyze` - Start URL analysis (expects JSON: `{"urls": ["url1", "url2"]}`)
- `GET /status/<session_id>` - Check analysis progress and results
- `GET /screenshot/<session_id>/<encoded_url>` - View screenshot of analyzed URL
- `DELETE /cleanup/<session_id>` - Manual cleanup of session data

## Security Features

- **Sandboxed Analysis**: URLs are analyzed in isolated environments
- **Temporary Storage**: Screenshots and data are automatically cleaned up
- **No Data Persistence**: Analysis results are only stored temporarily in memory
- **Local Processing**: All analysis happens on your local machine

