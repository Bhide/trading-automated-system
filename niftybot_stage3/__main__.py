import json
from .demo import sample_decision

if __name__ == "__main__":
    print(json.dumps(sample_decision().to_dict(), indent=2, ensure_ascii=False))
