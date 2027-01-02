"""Bundle only public application files for a fresh installation."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import os
os.chdir(Path(__file__).resolve().parent)
files = ['49tuku.nft','49tuku-firewall.service','VERSION','49tuku.service','server.py','marksix.graphql','schedule.graphql',
         'archive.json','history.json','macau.json','site/index.html','site/admin.html',
         'site/0.jpg','site/1.png','site/2.jpg']
files.extend(sorted(str(p) for p in Path('site/art').iterdir()
                    if p.suffix in ('.jpg','.png') and p.is_file()))
with ZipFile('49tuku-v2.4.zip','w',ZIP_DEFLATED) as z:
    z.write('deploy49.py','__main__.py')
    for f in files:
        z.write(f)
