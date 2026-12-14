"""Independent local worker process. Use a separate demo DB per model configuration."""
import argparse
import threading
from agent_server import worker_loop
from model_adapter import ChatAdapter

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",default="agent-demo.db")
    p.add_argument("--model-mode",choices=["scripted","chat"],default="scripted")
    args=p.parse_args()
    model=ChatAdapter.from_env() if args.model_mode=="chat" else None
    stop=threading.Event()
    try:
        worker_loop(args.db,stop,model)
    except KeyboardInterrupt:
        stop.set()

if __name__=="__main__":
    main()
