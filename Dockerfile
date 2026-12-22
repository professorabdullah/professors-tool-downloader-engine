
FROM python:3.12-slim

# Install required system tools
RUN apt-get update && apt-get install -y \
    ffmpeg \
    curl \
    ca-certificates \
    unzip \
    && rm -rf /var/lib/apt/lists/*

# Configure Deno
ENV DENO_INSTALL="/root/.deno"
ENV PATH="${DENO_INSTALL}/bin:${PATH}"

# Install Deno
RUN curl -fsSL https://deno.land/install.sh | sh

# Verify Deno installation
RUN deno --version

# Set working directory
WORKDIR /app

# Install Python packages
RUN pip install --no-cache-dir \
    "yt-dlp[default]" \
    fastapi \
    uvicorn[standard]

# Copy project files
COPY . .

# Render port
EXPOSE 10000

# Start downloader API
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "10000"]
