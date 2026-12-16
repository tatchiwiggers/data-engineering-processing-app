FROM python:3.12-slim

WORKDIR /app
COPY streamlit/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Theme and server settings live in .streamlit/config.toml, shared with Streamlit Community Cloud.
COPY .streamlit/ .streamlit/
COPY streamlit/app.py .

EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501"]
