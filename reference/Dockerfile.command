FROM python:3.12-slim
RUN useradd -m -u 10001 agent && mkdir /workspace
COPY reference/command_child.py /opt/agent/command_child.py
USER 10001:10001
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/python","-I","-B","-u","/opt/agent/command_child.py"]
