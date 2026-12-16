# WPC

# This file is part of the Warped Pinball WOC - Wifi Project.
# https://creativecommons.org/licenses/by-nc/4.0/
# This work is licensed under CC BY-NC 4.0
"""Routes only WPC boards define, imported by backend.py when present."""

from backend import add_route


@add_route("/api/time/trigger_midnight_madness", auth=True)
def app_triggerMidnightMadness(request):
    """
    @api
    summary: Immediately trigger Midnight Madness (WPC only)
    auth: true
    response:
      status_codes:
        - code: 200
          description: Event triggered
      body:
        example: "ok"
    @end
    """
    import Time

    Time.trigger_midnight_madness()


@add_route("/api/ball_search")
def app_ball_search(request):
    """
    @api
    summary: Ball search count and tilt warning setting (WPC only)
    response:
      status_codes:
        - code: 200
          description: Values returned; null where this title does not support one
      body:
        example:
            {
                "searches": 4,
                "tilt_warnings": 0
            }
    @end
    """
    import BallSearch

    return {"searches": BallSearch.searches, "tilt_warnings": BallSearch.tilt_warnings}


@add_route("/api/ball_search/reset", auth=True)
def app_ball_search_reset(request):
    """
    @api
    summary: Set the ball search count back to zero (WPC only)
    auth: true
    response:
      status_codes:
        - code: 200
          description: Count reset
      body:
        example: "ok"
    @end
    """
    import BallSearch

    if BallSearch.searches is not None:
        BallSearch.searches = 0
        BallSearch.save()


@add_route("/api/tilt/warnings", auth=True)
def app_tilt_warnings(request):
    """
    @api
    summary: Set the tilt warnings left for the ball in play, once or for every ball (WPC only)
    auth: true
    request:
      body:
        - name: warnings
          type: int
          required: true
          description: Warnings to give, 1 to 99. 1 is sudden death (the first warning tilts). 0 with every_ball goes back to the game's own setting
        - name: every_ball
          type: bool
          required: false
          description: Also give this many at the start of every ball from now on, kept across restarts
    response:
      status_codes:
        - code: 200
          description: Applied
        - code: 400
          description: Not supported on this title, or warnings out of range
      body:
        example: "ok"
    @end
    """
    import BallSearch

    warnings = request.data.get("warnings")
    if BallSearch.tilt_warnings is None or isinstance(warnings, bool) or not isinstance(warnings, int) or not 0 <= warnings <= 99:
        return "warnings must be 0 to 99 on a title with tilt support", 400
    BallSearch.set_tilt_warnings(warnings, bool(request.data.get("every_ball")))
