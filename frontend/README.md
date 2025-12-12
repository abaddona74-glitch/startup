# Startup Frontend (Next.js)

This is the Next.js frontend for the Startup project.

## Setup

1.  Install dependencies:
    ```bash
    npm install
    ```

2.  Run the development server:
    ```bash
    npm run dev
    ```

3.  Open [http://localhost:3000](http://localhost:3000) with your browser.

## Configuration

The backend URL can be configured directly in the UI. It defaults to `http://127.0.0.1:8000`.
If you are running the backend on Google Colab, copy the ngrok URL (or whatever tunnel URL you use) and paste it into the "Backend URL" input field at the top of the page.

## Deployment to Vercel

1.  Push this code to a GitHub repository.
2.  Import the project into Vercel.
3.  Deploy.

Note: Since the backend URL is dynamic (Colab), you don't strictly need to set it as a build-time environment variable. The UI allows you to change it at runtime.
