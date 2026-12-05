# Synthetic end-to-end production check

This fixture is deliberately synthetic. It contains no private or user-generated media.
The test injects local fake image, video and audio drivers, creates tiny test media in a
temporary directory, and exercises the real FastAPI routes:

`screenplay → assets → shots → image jobs → video jobs → audio job → timeline → MP4/EDL/XML export`

Run it from the repository root in the project virtual environment:

```bash
PYTHONPATH=backend .venv/bin/python -m unittest backend.tests.test_synthetic_e2e -v
```

The test does not call a cloud provider or inspect generated media. It verifies only
structured responses, persisted references, task status, retry behavior, and output
file metadata. The first synthetic video attempt intentionally fails; the same shot is
then retried independently and completes.
