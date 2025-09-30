FROM mcr.microsoft.com/playwright/python:v1.54.0-jammy

WORKDIR /app

COPY requirements.txt ./
RUN pip install -r requirements.txt --break-system-packages
RUN apt update && apt install -y make

COPY . .

CMD ["xvfb-run", "--auto-servernum", "--server-args='-screen 0 1920x1080x24'", "python3", "server.py"]
