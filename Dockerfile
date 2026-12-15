FROM python:3.13-alpine
WORKDIR /app
COPY app.py config.json ./
COPY art ./art
EXPOSE 8080
USER 65534
CMD ["python3", "app.py"]
