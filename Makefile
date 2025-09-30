# Load environment variables from .env file
include .env
export

# Name of the Docker image
IMAGE_NAME = phishext-server

# Default target: show help
.PHONY: help
help:
	@echo "Usage:"
	@echo "  make build      					 - Build the Docker image"
	@echo "  make run-server      				 - Run the server script"
	@echo "  make run-server-gpu      			 - Run the server script with GPU support"
	@echo "  make clean      					 - Remove the Docker image"

# Build the Docker image
.PHONY: build
build:
	docker build -t $(IMAGE_NAME) .

.PHONY: run-server
run-server:
	docker run --rm -it \
		--user $$(id -u):$$(id -g) \
		-v "$$(pwd):/app" \
		-v /usr/lib/wsl/lib:/usr/lib/wsl/lib:ro \
		-e LD_LIBRARY_PATH=/usr/lib/wsl/lib:$${LD_LIBRARY_PATH} \
		-e HUGGING_FACE_HUB_TOKEN=$${HUGGING_FACE_HUB_TOKEN} \
		-p 5000:5000 \
		-w /app \
		$(IMAGE_NAME) \
		python3 server.py

.PHONY: run-server-gpu
run-server-gpu:
	docker run --rm -it \
		--user $$(id -u):$$(id -g) \
		-v "$$(pwd):/app" \
		-v /usr/lib/wsl/lib:/usr/lib/wsl/lib:ro \
		-e LD_LIBRARY_PATH=/usr/lib/wsl/lib:$${LD_LIBRARY_PATH} \
		-e HUGGING_FACE_HUB_TOKEN=$${HUGGING_FACE_HUB_TOKEN} \
		--network=host \
		-w /app \
		--gpus all \
		--runtime=nvidia \
		$(IMAGE_NAME) \
		python3 server.py

# Remove the Docker image
.PHONY: clean
clean:
	docker rmi $(IMAGE_NAME)

