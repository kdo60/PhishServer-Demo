// =============================================================================
// GLOBAL VARIABLES AND CONFIGURATION
// =============================================================================

let scrapeEmails = document.getElementById('scrapeEmails');
let analyzeUrls = document.getElementById('analyzeUrls');
let list = document.getElementById('emailList');
let analysisResults = document.getElementById('analysisResults');

// Manual analysis elements
let manualUrlInput = document.getElementById('manualUrl');
let analyzeManualUrlBtn = document.getElementById('analyzeManualUrl');
let manualMessageArea = document.getElementById('manualMessageArea');
let manualResults = document.getElementById('manualResults');

// Server configuration
const SERVER_URL = 'http://localhost:5000';
let currentSession = null;
let analysisInProgress = false;
let pollInterval = null;
let longPollController = null;  // AbortController for long polling

// Storage keys
const STORAGE_KEYS = {
    CURRENT_SESSION: 'currentSession',
    ANALYSIS_IN_PROGRESS: 'analysisInProgress',
    CURRENT_URLS: 'currentUrls',
    RECENT_RESULTS: 'recentResults',
    LAST_RESULTS: 'lastResults'
};

// =============================================================================
// INITIALIZATION AND EVENT LISTENERS
// =============================================================================

// Initialize popup - restore state if analysis was in progress
document.addEventListener('DOMContentLoaded', async () => {
    initializeTabs();
    await restoreAnalysisState();
    await loadRecentResults();
    initializeManualAnalysis();
});

scrapeEmails.addEventListener('click', async () => {
    // Clear previous results and show loading
    list.innerHTML = '';
    if (analysisResults) {
        analysisResults.innerHTML = '';
    }
    
    // Clear any previous analysis state
    await clearAnalysisState();
    
    let loadingLi = document.createElement('li');
    loadingLi.innerText = 'Scanning current email for URLs...';
    loadingLi.style.color = '#0066cc';
    loadingLi.style.fontStyle = 'italic';
    list.appendChild(loadingLi);
    
    // Get current active tab
    let [tab] = await chrome.tabs.query({active: true, currentWindow: true});

    chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: scrapeURLsFromEmails,
    });
});

chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
    let urls = request.emails; // Keep the same property name for compatibility
    
    // Store URLs for analysis
    window.currentUrls = urls;
    
    // Display the URL list
    displayUrlList(urls);
});

// Add analysis functionality
if (analyzeUrls) {
    analyzeUrls.addEventListener('click', async () => {
        if (!window.currentUrls || window.currentUrls.length === 0) {
            showMessage('No URLs to analyze', 'error');
            return;
        }
        
        if (analysisInProgress) {
            showMessage('Analysis already in progress', 'warning');
            return;
        }
        
        await startAnalysis(window.currentUrls);
    });
}


function initializeTabs() {
    const tabBtns = document.querySelectorAll('.tab-btn');
    const tabContents = document.querySelectorAll('.tab-content');
    
    tabBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            const targetTab = btn.getAttribute('data-tab');
            
            // Remove active class from all tabs and contents
            tabBtns.forEach(b => b.classList.remove('active'));
            tabContents.forEach(c => c.classList.remove('active'));
            
            // Add active class to clicked tab and corresponding content
            btn.classList.add('active');
            document.getElementById(targetTab).classList.add('active');
        });
    });
}

// =============================================================================
// URL SCRAPING AND CONTENT SCRIPT FUNCTIONS
// =============================================================================

function scrapeURLsFromEmails() {
    // Enhanced URL regex that captures various URL formats
    const urlRegex = /https?:\/\/(www\.)?[-a-zA-Z0-9@:%._\+~#=]{1,256}\.[a-zA-Z0-9()]{1,6}\b([-a-zA-Z0-9()@:%_\+.~#?&//=]*)/gim;
    let urls = [];

    // Check if we're on Outlook
    if (window.location.hostname.includes('outlook')) {
        // Strategy 1: Look for the main email reading pane
        const outlookSelectors = [
            '.L72vd .ZOM9m .aVla3 .BS0OK'
        ];

        let foundUrls = [];

        // First, look for actual <a> tags with href attributes
        for (const selector of outlookSelectors) {
            const elements = document.querySelectorAll(selector);
            elements.forEach(element => {
                if (element && element.innerText && element.innerText.trim().length > 50) {
                    // Extract URLs from href attributes
                    const links = element.querySelectorAll('a[href]');
                    links.forEach(link => {
                        if (link.closest('.uSg02')) return; // Skip UI elements

                        let href = link.getAttribute('href');
                        if (href && (href.startsWith('http://') || href.startsWith('https://'))) {
                            if (href.endsWith('/')) {
                                console.warn('Removing trailing slash from URL:', href);
                                href = href.replace(/\/$/, ''); // Remove trailing slash
                                console.log('Updated URL:', href);
                            }
                            foundUrls.push(href);
                        }
                    });
                }
            });
        }

        if (foundUrls.length > 0) {
            urls = [...new Set(foundUrls)]; // Remove duplicates
        }
    }

    // Remove duplicates and clean up
    urls = urls.filter(url => {
        return url && url.length > 10 && (url.startsWith('http://') || url.startsWith('https://'));
    });

    chrome.runtime.sendMessage({emails: urls}); // Keep the same message format for compatibility
}

// =============================================================================
// ANALYSIS FUNCTIONS
// =============================================================================


async function loadRecentResults() {
    try {
        const storage = await chrome.storage.local.get([
            STORAGE_KEYS.LAST_RESULTS,
            STORAGE_KEYS.CURRENT_SESSION
        ]);

        if (storage[STORAGE_KEYS.LAST_RESULTS] && Object.keys(storage[STORAGE_KEYS.LAST_RESULTS]).length > 0) {
            // Only show if we're not currently in an active analysis
            if (!storage[STORAGE_KEYS.ANALYSIS_IN_PROGRESS]) {
                displayAnalysisResults(storage[STORAGE_KEYS.LAST_RESULTS], storage[STORAGE_KEYS.CURRENT_SESSION]);
                showMessage('Loaded previous analysis results', 'info');
            }
        }
    } catch (error) {
        console.error('Error loading recent results:', error);
    }
}


async function restoreAnalysisState() {
    try {
        const storage = await chrome.storage.local.get([
            STORAGE_KEYS.CURRENT_SESSION,
            STORAGE_KEYS.ANALYSIS_IN_PROGRESS,
            STORAGE_KEYS.CURRENT_URLS,
            STORAGE_KEYS.LAST_RESULTS
        ]);
        
        if (storage[STORAGE_KEYS.ANALYSIS_IN_PROGRESS] && storage[STORAGE_KEYS.CURRENT_SESSION]) {
            currentSession = storage[STORAGE_KEYS.CURRENT_SESSION];
            analysisInProgress = true;
            window.currentUrls = storage[STORAGE_KEYS.CURRENT_URLS] || [];
            
            showMessage(`Resuming analysis (Session: ${currentSession.substring(0, 8)}...)`, 'info');
            
            // Update UI state
            if (analyzeUrls) {
                analyzeUrls.disabled = true;
                analyzeUrls.textContent = 'Analyzing...';
                analyzeUrls.style.display = 'block';
            }
            
            // Add analysis indicator
            addAnalysisIndicator();
            
            // Display current URLs if available
            if (window.currentUrls && window.currentUrls.length > 0) {
                displayUrlList(window.currentUrls);
            }
            
            // Resume long polling
            startLongPolling();
        } else if (storage[STORAGE_KEYS.LAST_RESULTS]) {
            // Show last completed results if available
            showMessage('Showing previous analysis results', 'info');
            displayAnalysisResults(storage[STORAGE_KEYS.LAST_RESULTS], storage[STORAGE_KEYS.CURRENT_SESSION]);
        }
    } catch (error) {
        console.error('Error restoring analysis state:', error);
    }
}

async function saveAnalysisState() {
    try {
        await chrome.storage.local.set({
            [STORAGE_KEYS.CURRENT_SESSION]: currentSession,
            [STORAGE_KEYS.ANALYSIS_IN_PROGRESS]: analysisInProgress,
            [STORAGE_KEYS.CURRENT_URLS]: window.currentUrls || []
        });
    } catch (error) {
        console.error('Error saving analysis state:', error);
    }
}

async function clearAnalysisState() {
    try {
        await chrome.storage.local.remove([
            STORAGE_KEYS.CURRENT_SESSION,
            STORAGE_KEYS.ANALYSIS_IN_PROGRESS,
            STORAGE_KEYS.CURRENT_URLS
        ]);
    } catch (error) {
        console.error('Error clearing analysis state:', error);
    }
}

// =============================================================================
// UI DISPLAY AND INTERACTION FUNCTIONS
// =============================================================================

function displayUrlList(urls) {
    // Clear previous results
    list.innerHTML = '';
    
    if (!urls || urls.length === 0) {
        let li = document.createElement('li');
        li.innerText = 'No URLs found in the current email.';
        li.style.color = '#888';
        li.style.fontStyle = 'italic';
        list.appendChild(li);
        
        // Hide analyze button if no URLs
        if (analyzeUrls) {
            analyzeUrls.style.display = 'none';
        }
    } else {
        // Add a header showing count
        let header = document.createElement('li');
        header.innerText = `Found ${urls.length} URL(s):`;
        header.style.fontWeight = 'bold';
        header.style.backgroundColor = '#e7f3ff';
        header.style.color = '#0066cc';
        list.appendChild(header);
        
        urls.forEach((url, index) => {
            let li = document.createElement('li');
            li.innerHTML = `
                <div class="url-item">
                    <span class="url-text" title="Click to copy">${index + 1}. ${url}</span>
                    <span class="url-actions">
                        <button class="copy-btn" data-url="${url}">Copy</button>
                    </span>
                </div>
            `;
            
            // Add click to copy functionality
            const urlText = li.querySelector('.url-text');
            const copyBtn = li.querySelector('.copy-btn');
            
            const copyFunction = () => {
                navigator.clipboard.writeText(url).then(() => {
                    copyBtn.textContent = '✓ Copied!';
                    copyBtn.style.backgroundColor = '#28a745';
                    setTimeout(() => {
                        copyBtn.textContent = 'Copy';
                        copyBtn.style.backgroundColor = '';
                    }, 1500);
                });
            };
            
            urlText.addEventListener('click', copyFunction);
            copyBtn.addEventListener('click', copyFunction);
            
            list.appendChild(li);
        });
        
        // Show analyze button
        if (analyzeUrls && !analysisInProgress) {
            analyzeUrls.style.display = 'block';
            analyzeUrls.disabled = false;
        }
    }
}

// =============================================================================
// MANUAL ANALYSIS FUNCTIONS
// =============================================================================

function initializeManualAnalysis() {
    // Manual URL analysis
    analyzeManualUrlBtn.addEventListener('click', async () => {
        const url = manualUrlInput.value.trim();
        if (!url) {
            showManualMessage('Please enter a URL', 'error');
            return;
        }
        
        if (!isValidUrl(url)) {
            showManualMessage('Please enter a valid URL', 'error');
            return;
        }
        
        await analyzeManualUrl(url);
    });
}

function showManualMessage(message, type = 'info') {
    showMessage(message, type, manualMessageArea);
}

// Unified message display function
function showMessage(message, type = 'info', targetArea = null) {
    let messageArea = targetArea;
    
    // If no specific area provided, use the main message area
    if (!messageArea) {
        messageArea = document.getElementById('messageArea');
        if (!messageArea) {
            messageArea = document.createElement('div');
            messageArea.id = 'messageArea';
            messageArea.className = 'message-area';
            document.querySelector('.center').insertBefore(messageArea, list);
        }
    }
    
    messageArea.className = `message-area message-${type}`;
    messageArea.innerHTML = `<div class="message ${type}">${message}</div>`;
    
    // Auto-clear success/info messages after 3 seconds
    if (type === 'success' || type === 'info') {
        setTimeout(() => {
            if (messageArea && messageArea.innerHTML.includes(message)) {
                if (targetArea) {
                    messageArea.innerHTML = '';
                } else {
                    messageArea.textContent = '';
                    messageArea.className = 'message-area';
                }
            }
        }, 3000);
    }
}


async function startAnalysis(urls) {
    analysisInProgress = true;
    analyzeUrls.disabled = true;
    analyzeUrls.textContent = 'Analyzing...';
    
    // Add keep-open indicator
    addAnalysisIndicator();
    
    try {
        showMessage(`Starting analysis of ${urls.length} URLs...`, 'info');
        
        // Send URLs to server
        const response = await fetch(`${SERVER_URL}/analyze`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({ urls: urls })
        });
        
        if (!response.ok) {
            throw new Error(`Server error: ${response.status}`);
        }
        
        const result = await response.json();
        currentSession = result.session_id;
        
        // Save state to persist across popup resets
        await saveAnalysisState();
        
        showMessage(`Analysis started (Session: ${currentSession.substring(0, 8)}...)`, 'success');
        
        // Start long polling for results
        startLongPolling();
        
    } catch (error) {
        console.error('Analysis error:', error);
        showMessage(`Analysis failed: ${error.message}`, 'error');
        resetAnalysisState();
    }
}

function startLongPolling(isManual = false) {
    if (!currentSession) return;
    
    // Cancel any existing long poll
    if (longPollController) {
        longPollController.abort();
    }
    
    longPollController = new AbortController();
    longPollAnalysisResults(isManual);
}

// Unified long polling function for both email and manual analysis
async function longPollAnalysisResults(isManual = false) {
    if (!currentSession) return;
    
    try {
        const response = await fetch(`${SERVER_URL}/wait/${currentSession}?timeout=25`, {
            method: 'GET',
            signal: longPollController.signal
        });
        
        if (!response.ok) {
            throw new Error(`Long poll failed: ${response.status}`);
        }
        
        const data = await response.json();
        
        // Update progress
        if (data.progress_update) {
            const message = `Progress: ${data.processed_count}/${data.total_count} URLs analyzed`;
            isManual ? showManualMessage(message, 'info') : showMessage(message, 'info');
            setTimeout(() => longPollAnalysisResults(isManual), 1000);
            return;
        }
        
        // Check if completed
        if (data.completed) {
            if (data.status === 'completed') {
                if (!isManual) await clearAnalysisState();
                
                isManual ? displayManualResults(data.results) : displayAnalysisResults(data.results, currentSession);
                
                if (!isManual) resetAnalysisState();
                else analyzeManualUrlBtn.disabled = false;
                
                const successMsg = 'Analysis completed!';
                isManual ? showManualMessage(successMsg, 'success') : showMessage(successMsg, 'success');
            } else if (data.status === 'failed') {
                if (!isManual) await clearAnalysisState();
                
                const errorMsg = `Analysis failed: ${data.error || 'Unknown error'}`;
                isManual ? showManualMessage(errorMsg, 'error') : showMessage(errorMsg, 'error');
                
                if (!isManual) resetAnalysisState();
                else analyzeManualUrlBtn.disabled = false;
            }
        } else if (data.timeout) {
            const message = `Progress: ${data.processed_count}/${data.total_count} URLs analyzed`;
            isManual ? showManualMessage(message, 'info') : showMessage(message, 'info');
            setTimeout(() => longPollAnalysisResults(isManual), 2000);
        } else {
            setTimeout(() => longPollAnalysisResults(isManual), 1000);
        }
        
    } catch (error) {
        if (error.name === 'AbortError') {
            console.log('Long polling cancelled');
            return;
        }
        
        console.error('Long polling error:', error);
        const errorMsg = `Connection error: ${error.message}`;
        isManual ? showManualMessage(errorMsg, 'error') : showMessage(errorMsg, 'error');
        
        // Fallback to regular polling after a delay
        setTimeout(() => {
            if (analysisInProgress && currentSession || isManual && currentSession) {
                console.log('Falling back to regular polling');
                pollAnalysisResults(isManual);
            }
        }, 5000);
    }
}

// Unified regular polling function for both email and manual analysis
async function pollAnalysisResults(isManual = false) {
    if (!currentSession) return;
    
    try {
        const response = await fetch(`${SERVER_URL}/status/${currentSession}`);
        
        if (!response.ok) {
            throw new Error(`Status check failed: ${response.status}`);
        }
        
        const status = await response.json();
        
        // Update progress
        const message = `Progress: ${status.processed_count}/${status.total_count} URLs analyzed`;
        isManual ? showManualMessage(message, 'info') : showMessage(message, 'info');
        
        if (status.status === 'completed') {
            if (!isManual) await clearAnalysisState();
            
            isManual ? displayManualResults(status.results) : displayAnalysisResults(status.results, currentSession);
            
            if (!isManual) resetAnalysisState();
            else analyzeManualUrlBtn.disabled = false;
        } else if (status.status === 'failed') {
            if (!isManual) await clearAnalysisState();
            
            const errorMsg = `Analysis failed: ${status.error || 'Unknown error'}`;
            isManual ? showManualMessage(errorMsg, 'error') : showMessage(errorMsg, 'error');
            
            if (!isManual) resetAnalysisState();
            else analyzeManualUrlBtn.disabled = false;
        } else {
            // Continue polling
            pollInterval = setTimeout(() => pollAnalysisResults(isManual), 5000);
        }
        
    } catch (error) {
        console.error('Polling error:', error);
        const errorMsg = `Status check failed: ${error.message}`;
        isManual ? showManualMessage(errorMsg, 'error') : showMessage(errorMsg, 'error');
        
        if (!isManual) {
            await clearAnalysisState();
            resetAnalysisState();
        } else {
            analyzeManualUrlBtn.disabled = false;
        }
    }
}

// Unified function to display analysis results for both email and manual analysis
function displayResults(results, sessionId = null, isManual = false) {
    const resultsContainer = isManual ? manualResults : analysisResults;
    if (!resultsContainer) return;
    
    // Store the results for persistence (only for email analysis)
    if (!isManual) {
        chrome.storage.local.set({
            [STORAGE_KEYS.LAST_RESULTS]: results,
            [STORAGE_KEYS.CURRENT_SESSION]: sessionId || currentSession
        });
    }
    
    resultsContainer.innerHTML = '<h4>Analysis Results:</h4>';
    
    const resultsList = document.createElement('div');
    resultsList.className = 'results-list';
    
    Object.entries(results).forEach(([url, data]) => {
        const resultItem = document.createElement('div');
        resultItem.className = `result-item risk-${data.risk_level}`;
        
        const riskBadge = getRiskBadge(data.risk_level, data.category);
        const riskWarning = getRiskWarning(data.risk_level);
        
        // Create clickable URL for low risk and safe, otherwise show as text
        const urlDisplay = (data.risk_level === 'low' || data.risk_level === 'safe')
            ? `<a href="${url}" target="_blank" class="safe-url" title="Click to open in new tab">${truncateUrl(url)}</a>`
            : `<span class="url-short" title="${url}">${truncateUrl(url)}</span>`;
        
        resultItem.innerHTML = `
            <div class="result-header">
                ${urlDisplay}
                ${riskBadge}
            </div>
            <div class="result-details">
                <span class="category">Category: ${data.category}</span>
                ${data.has_screenshot ? 
                    `<button class="screenshot-btn" data-url="${url}">View Screenshot</button>` : 
                    '<span class="no-screenshot">No screenshot taken</span>'
                }
            </div>
            ${riskWarning}
            ${data.error ? `<div class="error-msg">Error: ${data.error}</div>` : ''}
        `;
        
        // Add screenshot viewing functionality
        const screenshotBtn = resultItem.querySelector('.screenshot-btn');
        if (screenshotBtn) {
            screenshotBtn.addEventListener('click', () => {
                viewScreenshot(url, sessionId || currentSession);
            });
        }
        
        resultsList.appendChild(resultItem);
    });
    
    resultsContainer.appendChild(resultsList);
    
    // Add cleanup button (only for email analysis)
    if (!isManual) {
        const cleanupBtn = document.createElement('button');
        cleanupBtn.textContent = 'Clear Results';
        cleanupBtn.className = 'cleanup-btn';
        cleanupBtn.addEventListener('click', cleanupSession);
        resultsContainer.appendChild(cleanupBtn);
    }
}

// Wrapper functions for backward compatibility
function displayAnalysisResults(results, sessionId = null) {
    displayResults(results, sessionId, false);
}

function displayManualResults(results) {
    displayResults(results, currentSession, true);
}

// =============================================================================
// UTILITY FUNCTIONS
// =============================================================================

function isValidUrl(string) {
    try {
        new URL(string);
        return true;
    } catch (_) {
        return false;
    }
}

function truncateUrl(url) {
    if (url.length <= 50) return url;
    return url.substring(0, 47) + '...';
}

function getRiskBadge(riskLevel, category) {
    const badges = {
        'high': '<span class="risk-badge risk-high">HIGH RISK</span>',
        'medium': '<span class="risk-badge risk-medium">MEDIUM RISK</span>',
        'low': '<span class="risk-badge risk-low">LOW RISK</span>',
        'safe': '<span class="risk-badge risk-safe">SAFE</span>',
        'unknown': '<span class="risk-badge risk-unknown">UNKNOWN</span>'
    };
    return badges[riskLevel] || badges['unknown'];
}

function getRiskWarning(riskLevel) {
    const warnings = {
        'high': '<div class="risk-warning risk-warning-high"><strong>HIGH RISK:</strong> This site may be attempting to steal your credentials. Do not enter passwords or personal information.</div>',
        'medium': '<div class="risk-warning risk-warning-medium"><strong>PROCEED WITH CARE:</strong> This site shows suspicious behavior. Verify the URL before continuing.</div>',
        'low': '<div class="risk-warning risk-warning-low">This site appears to be safe, but always verify URLs before entering sensitive information.</div>',
        'safe': '<div class="risk-warning risk-warning-safe">This URL is recognized as safe. No screenshot was taken.</div>',
        'unknown': '<div class="risk-warning risk-warning-unknown">Unable to determine risk level. Proceed with caution.</div>'
    };
    return warnings[riskLevel] || warnings['unknown'];
}

// =============================================================================
// STORAGE AND STATE MANAGEMENT
// =============================================================================

async function viewScreenshot(url, sessionIdParam = null) {
    // Use provided session ID, or try to get from storage, or fall back to current session
    let sessionId = sessionIdParam || currentSession;
    
    if (!sessionId) {
        try {
            const storage = await chrome.storage.local.get([STORAGE_KEYS.CURRENT_SESSION]);
            if (storage[STORAGE_KEYS.CURRENT_SESSION]) {
                sessionId = storage[STORAGE_KEYS.CURRENT_SESSION];
            }
        } catch (error) {
            console.error('Error getting stored session:', error);
        }
    }
    
    if (!sessionId) {
        showMessage('No session available for screenshot', 'error');
        return;
    }
    
    try {
        const encodedUrl = encodeURIComponent(url);
        const screenshotUrl = `${SERVER_URL}/screenshot/${sessionId}/${encodedUrl}`;
        
        // Create modal overlay for screenshot viewing within popup
        const modal = document.createElement('div');
        modal.className = 'screenshot-modal';
        modal.innerHTML = `
            <div class="modal-content">
                <div class="modal-header">
                    <h3>Screenshot - ${truncateUrl(url)}</h3>
                    <button class="close-modal">&times;</button>
                </div>
                <div class="modal-body">
                    <img src="${screenshotUrl}" alt="Screenshot" class="screenshot-image" 
                         onload="this.style.display='block'" 
                         onerror="this.parentNode.innerHTML='<p>Failed to load screenshot</p>'"
                         style="display:none;" />
                    <div class="loading-screenshot">Loading screenshot...</div>
                </div>
                <div class="modal-footer">
                    <button class="open-new-tab-btn">Open in New Tab</button>
                </div>
            </div>
        `;
        
        // Add click handlers
        modal.querySelector('.close-modal').onclick = () => modal.remove();
        modal.querySelector('.open-new-tab-btn').onclick = () => window.open(screenshotUrl, '_blank');
        modal.onclick = (e) => {
            if (e.target === modal) modal.remove();
        };
        
        // Hide loading when image loads
        const img = modal.querySelector('.screenshot-image');
        img.onload = () => {
            modal.querySelector('.loading-screenshot').style.display = 'none';
            img.style.display = 'block';
        };
        
        // Add to popup
        document.body.appendChild(modal);
        
    } catch (error) {
        console.error('Screenshot error:', error);
        showMessage(`Failed to view screenshot: ${error.message}`, 'error');
    }
}

async function cleanupSession() {
    if (!currentSession) return;
    
    try {
        await fetch(`${SERVER_URL}/cleanup/${currentSession}`, {
            method: 'DELETE'
        });
        
        currentSession = null;
        await clearAnalysisState(); // Clear persistent state
        
        if (analysisResults) {
            analysisResults.innerHTML = '';
        }
        showMessage('Results cleared', 'info');
        
    } catch (error) {
        console.error('Cleanup error:', error);
        showMessage(`Cleanup failed: ${error.message}`, 'error');
    }
}

function resetAnalysisState() {
    analysisInProgress = false;
    
    // Clear polling interval
    if (pollInterval) {
        clearTimeout(pollInterval);
        pollInterval = null;
    }
    
    // Cancel long polling
    if (longPollController) {
        longPollController.abort();
        longPollController = null;
    }
    
    // Remove analysis indicator
    removeAnalysisIndicator();
    
    if (analyzeUrls) {
        analyzeUrls.disabled = false;
        analyzeUrls.textContent = 'Analyze URLs';
    }
}

function addAnalysisIndicator() {
    // Remove any existing indicator
    removeAnalysisIndicator();
    
    const indicator = document.createElement('div');
    indicator.id = 'analysisIndicator';
    indicator.className = 'analysis-indicator active';
    indicator.innerHTML = `
        Analysis in progress...<br>
        <small>Keep this popup open to see results!</small>
    `;
    
    // Insert after message area
    const messageArea = document.getElementById('messageArea');
    const center = document.querySelector('.center');
    if (messageArea) {
        messageArea.insertAdjacentElement('afterend', indicator);
    } else {
        center.insertBefore(indicator, list.parentElement);
    }
}

function removeAnalysisIndicator() {
    const indicator = document.getElementById('analysisIndicator');
    if (indicator) {
        indicator.remove();
    }
}




async function analyzeManualUrl(url) {
    try {
        showManualMessage('Analyzing URL...', 'info');
        analyzeManualUrlBtn.disabled = true;
        
        const response = await fetch(`${SERVER_URL}/analyze`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify({
                urls: [url],
                source: 'manual'
            })
        });
        
        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }
        
        const result = await response.json();
        currentSession = result.session_id;
        
        showManualMessage('Analysis started, please wait...', 'info');
        
        // Start long polling for results
        startLongPolling(true);
        
    } catch (error) {
        console.error('Manual URL analysis error:', error);
        showManualMessage(`Analysis failed: ${error.message}`, 'error');
        analyzeManualUrlBtn.disabled = false;
    }
}