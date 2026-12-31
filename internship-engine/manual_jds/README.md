# Manual Job Descriptions Drop-in

Found a great internship on **Internshala, LinkedIn, Wellfound, or Unstop**?
Don't use browser bots—just copy-paste the JD into a `.txt` file here (e.g., `acme__fullstack_intern.txt`) using this optional header format:

```text
Company: Acme Tech
Role: Full Stack Developer Intern
URL: https://wellfound.com/jobs/12345
Location: Remote, India

Paste the full job description here...
```

Then run:
```powershell
python -m src.pipeline run --offline
```
Or tailor a single role immediately without even creating a file:
```powershell
python -m src.pipeline tailor --company "Acme Tech" --role "Full Stack Developer Intern" --jd-file path\to\jd.txt
```
