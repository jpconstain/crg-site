# Read by itself when gunicorn starts. The market is worked out inside the one worker, in the background.
def post_worker_init(worker):
    import market_auto
    market_auto.start()
