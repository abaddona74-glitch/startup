from transcribe import ensure_model_loaded

if __name__ == '__main__':
    print('Starting blocking model download/load...')
    try:
        model = ensure_model_loaded('large-v3-turbo')
        print('Model loaded:', type(model))
    except Exception as e:
        print('Model load failed:', e)
        raise
