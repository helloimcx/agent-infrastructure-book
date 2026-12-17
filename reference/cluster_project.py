"""Multi-node Project Harness profile, placement hook and safe task projection."""
from dataclasses import asdict,dataclass
from remote_managed_project import RemoteManagedProfile,RemoteProjectStore,initialize_remote
from cluster_control import initialize_nodes,reserve_cluster


@dataclass(frozen=True)
class ClusterProfile(RemoteManagedProfile):
    contract:str="cluster-managed-project-v1"
    def __post_init__(self):
        cfg=asdict(self);cfg["contract"]="remote-managed-project-v1";RemoteManagedProfile(**cfg)
        if self.contract!="cluster-managed-project-v1": raise ValueError("dedicated cluster profile required")


def initialize_cluster(dsn,profile,bindings,schema="agent_cluster"):
    if not isinstance(profile,ClusterProfile) or schema in ("agent_managed","agent_remote_managed"): raise ValueError("dedicated cluster profile/schema required")
    capacity=sum(b.capacity for b in bindings)
    initialize_remote(dsn,profile,capacity,schema)
    initialize_nodes(dsn,schema,bindings)


class ClusterProjectStore(RemoteProjectStore):
    def __init__(self,dsn,profile,schema="agent_cluster"):
        if not isinstance(profile,ClusterProfile): raise ValueError("cluster profile required")
        super().__init__(dsn,profile,schema)
        try: self.db.execute("SELECT 1 FROM sandbox_nodes LIMIT 1")
        except BaseException: self.close();raise

    def reserve_resource(self,run_id): return reserve_cluster(self.db,run_id)

    def _task_projection(self,rid):
        task=super()._task_projection(rid)
        if task is not None and task["sandbox"] is not None:
            row=self.db.execute("""SELECT n.node_id,n.provider_id,CASE WHEN n.health='healthy' AND n.healthy_until<=clock_timestamp()
                THEN 'stale' ELSE n.health END FROM sandbox_resources s JOIN sandbox_nodes n USING(node_id) WHERE s.run_id=%s""",(rid,)).fetchone()
            task["sandbox"].update(dict(zip(("node_id","provider_id","node_health"),row)))
        return task
