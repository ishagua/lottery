"""Generate files in a new directory without changing the running service."""
import sys
from pathlib import Path
from deploy49 import domains, bind, http, config, ROOT

out = Path(sys.argv[1])
names = domains()
source = bind(Path('server.py').read_text(),names)
marker = "host=MAIN_HOST if not i else ''"
if source.count(marker)!=1:
    raise SystemExit('无法定位初始站点配置')
out.mkdir(mode=0o700)
(out/'server.py').write_text(source.replace(marker,'host='+repr(names)+'[i]'))
(out/'http.conf').write_text(http(names,ROOT))
(out/'https.conf').write_text(config(names,Path('/etc/letsencrypt/live')/('49tuku-'+names[0])))
(out/'domains').write_text(' '.join(names)+'\n')
