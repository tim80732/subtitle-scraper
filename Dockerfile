FROM alpine:3.25
# libarchive-tools opens zip, rar and 7z; numpy compares the timing; mkvtoolnix corrects track labels
RUN apk add --no-cache python3 py3-numpy ffmpeg libarchive-tools mkvtoolnix tzdata
WORKDIR /app
COPY app/ .
RUN python3 -m compileall -q .
ENV PYTHONUNBUFFERED=1
# nobody:users, the owner of the media files on Unraid
USER 99:100
EXPOSE 7790
CMD ["python3", "main.py"]
