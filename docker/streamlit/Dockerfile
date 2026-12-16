FROM python:3.12-slim

WORKDIR /app
COPY streamlit/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY streamlit/app.py .

EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true", "--theme.base=dark", "--theme.backgroundColor=#191919", "--theme.secondaryBackgroundColor=#262626", "--theme.textColor=#efefef", "--theme.primaryColor=#338ced"]
