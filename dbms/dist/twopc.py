"""Two-phase commit across shards (CSAI302 Milestone 5).

The coordinator writes a decision record, asks every participant to prepare
(which locks the rows and can still be rolled back), and then commits or
aborts all of them. A participant that votes no, or that fails to answer,
makes the whole transaction abort. A decision that has been written is final:
if the coordinator restarts, recovery re-sends the recorded decision.
"""
import pickle
import os


class Participant:
    """One shard: stages writes, then commits or aborts them."""

    def __init__(self, name, store):
        self.name = name
        self.store = store
        self.prepared = {}      # txid -> list of (key, value)
        self.committed = set()
        self.aborted = set()
        self.fail_prepare = False

    def prepare(self, txid, writes):
        if self.fail_prepare:
            return False
        self.prepared[txid] = list(writes)
        return True

    def commit(self, txid, writes=None):
        for key, value in (writes if writes is not None else self.prepared.pop(txid, [])):
            self.store[key] = value
        self.prepared.pop(txid, None)
        self.committed.add(txid)
        return True

    def abort(self, txid):
        self.prepared.pop(txid, None)
        self.aborted.add(txid)
        return True


class Coordinator:
    def __init__(self, directory, participants):
        self.participants = {participant.name: participant for participant in participants}
        self.path = os.path.join(directory, "decisions.pkl")
        os.makedirs(directory, exist_ok=True)
        self.decisions = self._load()

    def _load(self):
        if os.path.exists(self.path):
            with open(self.path, "rb") as f:
                return pickle.load(f)
        return {}

    def _record(self, txid, decision, writes=None):
        self.decisions[txid] = {"decision": decision, "writes": dict(writes or {})}
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump(self.decisions, f, protocol=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def run(self, txid, writes):
        """writes: {participant name: [(key, value), ...]}"""
        votes = {}
        for name, batch in writes.items():
            participant = self.participants[name]
            votes[name] = participant.prepare(txid, batch)
        if all(votes.values()):
            self._record(txid, "commit", writes)
            for name in writes:
                self.participants[name].commit(txid)
            return "commit"
        self._record(txid, "abort", writes)
        for name in writes:
            self.participants[name].abort(txid)
        return "abort"

    def recover(self):
        """Re-send the recorded decision for anything that did not finish."""
        replayed = 0
        for txid, record in self.decisions.items():
            decision = record["decision"] if isinstance(record, dict) else record
            writes = record.get("writes", {}) if isinstance(record, dict) else {}
            for name, participant in self.participants.items():
                if writes and name not in writes:
                    continue
                if decision == "commit" and txid not in participant.committed:
                    participant.commit(txid, writes.get(name))
                    replayed += 1
                elif decision == "abort" and txid not in participant.aborted:
                    participant.abort(txid)
                    replayed += 1
        return replayed
