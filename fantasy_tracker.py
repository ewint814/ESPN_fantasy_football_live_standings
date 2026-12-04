"""
Render start command.
The service Settings run this file. It starts the app in fantasy_tracker_realtime.py.
"""

if __name__ == "__main__":
    # Import and run the real-time tracker
    import logging

    from fantasy_tracker_realtime import FantasyTracker

    logger = logging.getLogger(__name__)

    try:
        tracker = FantasyTracker()
        tracker.run(debug=False)
    except KeyboardInterrupt:
        logger.info("\n👋 Shutting down Fantasy Tracker...")
    except Exception as e:
        logger.error(f"❌ Fatal error: {e}", exc_info=True)
