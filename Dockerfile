FROM python:3.11-slim

# No third-party packages: the PDF reader, the layout engine and the table
# reconstruction are all standard library. See requirements.txt.
WORKDIR /w
COPY . /w

# Parse a paper:  docker run --rm -v "$PWD/input:/input" -v "$PWD/out:/app/output" IMAGE
# Harness entry:  docker run --rm -v "$PWD/input:/input" -v "$PWD/out:/app/output" IMAGE case
CMD ["python3", "run.py", "case", "/input/case.json", "--out", "/app/output"]
